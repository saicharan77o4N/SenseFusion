"""Experimental causal LiDAR/IMU moving initialization; never enabled implicitly."""
from dataclasses import dataclass
import math

import numpy as np

from .imu_initialization import StationaryInitializer
from .imu_motion import so3_exp, vector
from .lidar_odometry import valid_transform


def rotation_log(r):
    angle=math.acos(float(np.clip((np.trace(r)-1)/2,-1.,1.)))
    if angle>math.pi-.01: raise ValueError('rotation_too_large')
    v=np.array((r[2,1]-r[1,2],r[0,2]-r[2,0],r[1,0]-r[0,1]))
    return v*.5 if angle<1e-8 else v*(angle/(2*math.sin(angle)))


@dataclass(frozen=True)
class MovingInitializationReport:
    timestamp_ns: int
    ready: bool
    reasons: tuple
    metrics: dict
    segment: int | None
    velocity_initial_m_s: tuple | None = None
    velocity_imu_m_s: tuple | None = None
    gravity_local_m_s2: tuple | None = None
    gyro_bias_rad_s: tuple | None = None
    accel_bias_m_s2: tuple | None = None
    position_imu_m: tuple | None = None
    rotation_local_from_imu: tuple | None = None


class MovingImuInitializer:
    """Batch LS over a bounded causal window of accepted LiDAR/IMU data.

    Poses fix the local gauge. Estimates assume constant sensor biases,
    constant gravity and synchronized calibrated rigid sensors.
    """
    def __init__(self,extrinsic,*,imu_sensor_id='ouster_imu'):
        a=np.asarray(extrinsic.imu_from_lidar,dtype=float); b=np.asarray(extrinsic.lidar_from_imu,dtype=float)
        if not valid_transform(a) or not valid_transform(b) or not np.allclose(a@b,np.eye(4),atol=1e-6):
            raise ValueError('Invalid LiDAR–IMU calibration')
        self.history=StationaryInitializer(extrinsic,overrides={'window_ns':4_000_000_000,'max_lidar_poses':50},
                                           imu_sensor_id=imu_sensor_id)
        self.last_report=None

    def _report(self,now,segment,reasons,metrics,**values):
        self.last_report=MovingInitializationReport(now,not reasons,tuple(reasons),metrics,segment,**values)
        return self.last_report

    def observe(self,item,odom):
        # Reuse the existing causal health, identity, segment, registration and
        # timestamp admission policy; do not reuse its stationary acceptance.
        self.last_report=None
        self.history.observe(item,odom)
        now=item.observation.timestamp_ns; poses=list(self.history.poses); imu=list(self.history.imu)
        metrics={'lidar_poses':len(poses),'imu_samples':len(imu)}
        obs=item.observation; health=item.health
        imus=[] if health is None else [x for x in health.sensors if x.modality=='imu' and x.decision_timestamp_ns==now]
        if (obs.imu_readings and (len(imus)!=1 or getattr(imus[0],'measurement_timestamp_ns',None)!=obs.imu_readings[-1].timestamp_ns or
                odom.registration is None or odom.registration.target_timestamp_ns!=obs.previous_scan_timestamp_ns)):
            self.history.imu.clear(); self.history.poses.clear(); self.history.last_sample=None; self.history.segment=None
            return self._report(now,None,('incompatible_interval_or_health_timestamp',),metrics)
        if len(poses)<12 or len(imu)<80 or not poses or poses[-1][0]-poses[0][0]<1_000_000_000:
            return self._report(now,self.history.segment,('insufficient_valid_history',),metrics)
        # A window must consist of exactly matched, consecutive LiDAR intervals.
        if any(b[0]-a[0]>self.history.config['max_lidar_gap_ns'] for a,b in zip(poses,poses[1:])):
            return self._report(now,self.history.segment,('lidar_gap',),metrics)
        segments=[]; total_rotation=0.
        try:
            for (ta,pa),(tb,pb) in zip(poses,poses[1:]):
                rows=[s for s in imu if ta<s[0]<=tb]
                if not rows or any(b-a>self.history.config['max_imu_gap_ns'] for a,b in zip([ta]+[s[0] for s in rows],[s[0] for s in rows]+[tb])):
                    return self._report(now,self.history.segment,('imu_gap',),metrics)
                delta=rotation_log(pa[:3,:3].T@pb[:3,:3]); total_rotation+=float(np.linalg.norm(delta))
                segments.append((ta,tb,pa,pb,rows,delta))
        except (ValueError,TypeError,np.linalg.LinAlgError):
            return self._report(now,self.history.segment,('invalid_pose_rotation',),metrics)
        metrics['total_rotation_rad']=total_rotation
        if total_rotation<.3:
            return self._report(now,self.history.segment,('insufficient_rotation_excitation',),metrics)

        def gyro_errors(bias):
            errors=[]
            for ta,tb,pa,pb,rows,delta in segments:
                r=np.eye(3); last=ta
                for ts,w,_ in rows:
                    r=r@so3_exp((w-bias)*((ts-last)/1e9)); last=ts
                r=r@so3_exp((rows[-1][1]-bias)*((tb-last)/1e9))
                errors.extend(rotation_log(r.T@pa[:3,:3].T@pb[:3,:3])/((tb-ta)/1e9))
            return np.asarray(errors)
        try:
            bias=np.zeros(3)
            for _ in range(8):
                error=gyro_errors(bias); eps=1e-5
                jac=np.column_stack([(gyro_errors(bias+np.eye(3)[i]*eps)-error)/eps for i in range(3)])
                change,_,rank,singular=np.linalg.lstsq(jac,-error,rcond=None)
                if rank!=3 or singular[-1]<=0 or singular[0]/singular[-1]>100.: raise ValueError('unobservable_gyro_bias')
                bias+=change
                if np.linalg.norm(change)<1e-8: break
            gyro_residual=float(np.sqrt(np.mean(gyro_errors(bias)**2)))
        except (ValueError,np.linalg.LinAlgError,OverflowError):
            return self._report(now,self.history.segment,('gyro_fit_failed',),metrics)
        metrics.update({'gyro_residual_rad_s':gyro_residual,'gyro_bias_norm_rad_s':float(np.linalg.norm(bias))})
        if gyro_residual>.03 or np.linalg.norm(bias)>.25:
            return self._report(now,self.history.segment,('gyro_residual_or_bias_limit',),metrics)

        # Integrate the known R*f and the matrix R against time. Position
        # equations are linear in initial velocity, gravity and accel bias.
        p0=poses[0][1][:3,3]; q=np.zeros(3); qv=np.zeros(3); bmat=np.zeros((3,3)); bv=np.zeros((3,3))
        design=[]; targets=[]
        for ta,tb,pa,pb,rows,delta in segments:
            last=ta
            steps=[(s[0],s[2]) for s in rows]
            if rows[-1][0]<tb: steps.append((tb,rows[-1][2]))
            for ts,force in steps:
                dt=(ts-last)/1e9; fraction=((last-ta)+(ts-ta))/(2*(tb-ta))
                rotation=pa[:3,:3]@so3_exp(delta*fraction); af=rotation@force
                q+=qv*dt+.5*af*dt**2; qv+=af*dt
                bmat+=bv*dt+.5*rotation*dt**2; bv+=rotation*dt; last=ts
            elapsed=(tb-poses[0][0])/1e9
            design.append(np.hstack((np.eye(3)*elapsed,np.eye(3)*(.5*elapsed**2),-bmat.copy())))
            targets.append(pb[:3,3]-p0-q)
        a=np.vstack(design); y=np.concatenate(targets); norms=np.linalg.norm(a,axis=0)
        if np.any(norms<1e-10): return self._report(now,self.history.segment,('translation_unobservable',),metrics)
        scaled=a/norms; singular=np.linalg.svd(scaled,compute_uv=False)
        rank=int(np.linalg.matrix_rank(scaled)); condition=float(singular[0]/singular[-1]) if singular[-1]>1e-12 else math.inf
        metrics.update({'translation_rank':rank,'translation_condition':condition})
        if rank<9 or condition>200.:
            return self._report(now,self.history.segment,('translation_unobservable_or_ill_conditioned',),metrics)
        solution=np.linalg.lstsq(scaled,y,rcond=None)[0]/norms
        v0=solution[:3]; gravity=solution[3:6]; accel_bias=solution[6:9]
        residual=float(np.sqrt(np.mean((a@solution-y)**2)))
        metrics.update({'position_residual_m':residual,'gravity_norm_m_s2':float(np.linalg.norm(gravity)),
                        'accel_bias_norm_m_s2':float(np.linalg.norm(accel_bias))})
        elapsed=(poses[-1][0]-poses[0][0])/1e9; velocity=v0+gravity*elapsed+qv-bv@accel_bias
        if (residual>.05 or abs(np.linalg.norm(gravity)-9.80665)>.5 or np.linalg.norm(accel_bias)>1.5 or
                np.linalg.norm(v0)>15 or np.linalg.norm(velocity)>15):
            return self._report(now,self.history.segment,('translation_residual_or_physical_limit',),metrics)
        pose=poses[-1][1]
        return self._report(now,self.history.segment,(),metrics,velocity_initial_m_s=tuple(v0),velocity_imu_m_s=tuple(velocity),
            gravity_local_m_s2=tuple(gravity),gyro_bias_rad_s=tuple(bias),accel_bias_m_s2=tuple(accel_bias),
            position_imu_m=tuple(pose[:3,3]),rotation_local_from_imu=tuple(tuple(x) for x in pose[:3,:3]))

    def initialize_estimator(self,estimator,report):
        if report is not self.last_report or not report.ready or report.timestamp_ns!=self.history.last_decision:
            raise ValueError('A current validated moving initialization is required')
        estimator.initialize(report.timestamp_ns,rotation_world_from_imu=np.asarray(report.rotation_local_from_imu),
            position_m=report.position_imu_m,velocity_m_s=report.velocity_imu_m_s,gravity_world_m_s2=report.gravity_local_m_s2,
            coordinate_frame='lidar_segment_'+str(report.segment),provenance='experimental_moving_lidar_imu_initialization')
        estimator.gyro_bias=vector(report.gyro_bias_rad_s); estimator.accel_bias=vector(report.accel_bias_m_s2)
        self.last_report=None
