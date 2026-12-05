"""Opt-in, causal stationary initialization from IMU and LiDAR evidence."""
from collections import deque
from dataclasses import dataclass
import json
import math
from pathlib import Path
import numpy as np

from src.sensor_health import Eligibility
from .imu_motion import lidar_pose_to_imu, vector
from .lidar_odometry import OdometryStatus, valid_transform


@dataclass(frozen=True)
class InitializationReport:
    timestamp_ns: int
    ready: bool
    reasons: tuple
    metrics: dict
    gyro_bias_rad_s: tuple | None
    gravity_local_m_s2: tuple | None
    velocity_imu_m_s: tuple | None
    position_imu_m: tuple | None
    rotation_local_from_imu: tuple | None
    segment: int | None
    provenance: tuple


def velocity_from_poses(poses):
    """OLS slope of already lever-arm-corrected positions using integer time offsets."""
    if len(poses)<3 or any(type(t) is not int for t,_ in poses): raise ValueError('Need distinct integer timestamps')
    if any(a[0]>=b[0] for a,b in zip(poses,poses[1:])): raise ValueError('Pose timestamps must increase')
    x=np.array([(t-poses[0][0])/1e9 for t,_ in poses]); p=np.array([vector(v) for _,v in poses])
    centered=x-x.mean(); denom=float(centered@centered)
    if denom<=0: raise ValueError('Unobservable velocity')
    v=(centered[:,None]*(p-p.mean(axis=0))).sum(axis=0)/denom
    interval=np.diff(p,axis=0)/np.diff(x)[:,None]
    inconsistency=float(np.max(np.linalg.norm(interval-v,axis=1)))
    return v,inconsistency


class StationaryInitializer:
    """Window-only gates; no reference poses, GPS, future samples, or hidden labels."""
    def __init__(self,extrinsic,config_path=None,*,overrides=None,imu_sensor_id='ouster_imu'):
        if not isinstance(imu_sensor_id, str) or not imu_sensor_id.strip():
            raise ValueError('Invalid initialization IMU identity')
        self.imu_sensor_id = imu_sensor_id
        path=Path(config_path) if config_path else Path(__file__).resolve().parents[2]/'config/imu_initialization.json'
        self.config=json.loads(path.read_text(encoding='utf-8')); self.config.update(overrides or {}); c=self.config
        if c.get('schema_version')!=1: raise ValueError('Invalid initialization config')
        for k in ('window_ns','min_imu_samples','min_lidar_poses','max_imu_samples','max_lidar_poses','max_imu_gap_ns','max_lidar_gap_ns'):
            if type(c[k]) is not int or c[k]<=0: raise ValueError('Invalid initialization count or time')
        if c['min_lidar_poses']<3 or c['min_imu_samples']<2: raise ValueError('Insufficient initialization history')
        if c['max_imu_samples']<c['min_imu_samples'] or c['max_lidar_poses']<c['min_lidar_poses']: raise ValueError('Invalid bounded history')
        for k in ('min_reliability','min_registration_fitness','max_registration_rmse_m','max_gyro_mean_rad_s','max_gyro_std_rad_s','gravity_m_s2','max_accel_norm_error_m_s2','max_accel_std_m_s2','max_stationary_speed_m_s','max_lidar_angular_speed_rad_s','max_velocity_inconsistency_m_s','max_accelerometer_bias_norm_m_s2'):
            if isinstance(c[k],bool) or not isinstance(c[k],(int,float)) or not math.isfinite(c[k]) or c[k]<=0: raise ValueError('Invalid initialization threshold')
        if c['min_reliability']>1 or c['min_registration_fitness']>1: raise ValueError('Invalid eligibility threshold')
        if c['accelerometer_bias_m_s2'] is not None:
            bias=vector(c['accelerometer_bias_m_s2'])
            if np.linalg.norm(bias)>c['max_accelerometer_bias_norm_m_s2'] or not isinstance(c['accelerometer_bias_provenance'],str) or not c['accelerometer_bias_provenance'].strip(): raise ValueError('Bias requires bounded value and explicit provenance')
        self.extrinsic=extrinsic; self.imu=deque(maxlen=c['max_imu_samples']); self.poses=deque(maxlen=c['max_lidar_poses']); self.last_decision=None; self.last_sample=None; self.segment=None; self._last_report=None

    def _emit(self,report):
        self._last_report=report
        return report

    def observe(self,item,odom):
        obs=item.observation; now=obs.timestamp_ns; c=self.config
        if type(now) is not int or (self.last_decision is not None and now<=self.last_decision):
            self._last_report=None
            raise ValueError('Initialization decisions must advance')
        self.last_decision=now
        h=item.health
        imus=[x for x in h.sensors if x.modality=='imu' and x.decision_timestamp_ns==now] if h and h.timestamp_ns==now else []
        lidars=[x for x in h.sensors if x.modality=='lidar' and x.decision_timestamp_ns==now] if h and h.timestamp_ns==now else []
        usable=len(imus)==1 and imus[0].reliability.eligibility==Eligibility.ELIGIBLE and imus[0].reliability.effective_score is not None and imus[0].reliability.effective_score>=c['min_reliability']
        lidar_ok=(len(lidars)==1 and lidars[0].reliability.eligibility==Eligibility.ELIGIBLE and lidars[0].reliability.effective_score is not None and lidars[0].reliability.effective_score>=c['min_reliability'] and
                  odom.status==OdometryStatus.ACCEPTED and odom.continuity and type(odom.segment) is int and odom.segment>=0 and odom.timestamp_ns==now and odom.frame=='os1_lidar' and odom.sensor_id==lidars[0].sensor_id and
                  odom.local_pose is not None and valid_transform(np.asarray(odom.local_pose)) and odom.registration is not None and
                  odom.registration.status=='accepted' and isinstance(odom.registration.fitness,(int,float)) and math.isfinite(odom.registration.fitness) and odom.registration.fitness>=c['min_registration_fitness'] and
                  isinstance(odom.registration.inlier_rmse_m,(int,float)) and math.isfinite(odom.registration.inlier_rmse_m) and 0<=odom.registration.inlier_rmse_m<=c['max_registration_rmse_m'] and odom.registration.source_timestamp_ns==now and type(odom.registration.target_timestamp_ns) is int and odom.registration.target_timestamp_ns<now and odom.registration.source_sensor_id==odom.sensor_id and odom.registration.target_sensor_id==odom.sensor_id and odom.sensor_reliability is not None and math.isclose(odom.sensor_reliability,lidars[0].reliability.effective_score,rel_tol=0,abs_tol=1e-12))
        if not usable or not lidar_ok or obs.imu_availability!='available' or not obs.imu_readings:
            self.imu.clear(); self.poses.clear(); self.last_sample=None; self.segment=None
            return self._emit(InitializationReport(now,False,('imu_or_lidar_unavailable_or_unreliable',),{},None,None,None,None,None,None,('no_reference_or_gps',)))
        if self.segment is not None and odom.segment!=self.segment:
            self.imu.clear(); self.poses.clear(); self.last_sample=None
        self.segment=odom.segment
        if self.poses and odom.registration.target_timestamp_ns!=self.poses[-1][0]:
            self.imu.clear(); self.poses.clear(); self.last_sample=None
        pose=lidar_pose_to_imu(odom.local_pose,self.extrinsic)
        if self.poses and now-self.poses[-1][0]>c['max_lidar_gap_ns']:
            self.imu.clear(); self.poses.clear(); self.last_sample=None
        if (type(obs.previous_scan_timestamp_ns) is not int or type(obs.imu_readings[0].timestamp_ns) is not int or
                obs.imu_readings[0].timestamp_ns-obs.previous_scan_timestamp_ns>c['max_imu_gap_ns']):
            self.imu.clear(); self.poses.clear(); self.last_sample=None
            return self._emit(InitializationReport(now,False,('imu_gap_from_interval_start',),{},None,None,None,None,None,self.segment,('no_reference_or_gps',)))
        for s in obs.imu_readings:
            if (type(obs.previous_scan_timestamp_ns) is not int or type(s.timestamp_ns) is not int or not obs.previous_scan_timestamp_ns<s.timestamp_ns<=now or s.sensor_id!=imus[0].sensor_id or s.sensor_id!=self.imu_sensor_id or type(s.relative_timestamp_ns) is not int or s.relative_timestamp_ns!=s.timestamp_ns-(now-obs.relative_timestamp_ns) or
                (self.last_sample is not None and (s.timestamp_ns<=self.last_sample or s.timestamp_ns-self.last_sample>c['max_imu_gap_ns']))):
                self.imu.clear(); self.poses.clear(); self.last_sample=None
                return self._emit(InitializationReport(now,False,('imu_order_or_gap',),{},None,None,None,None,None,self.segment,('no_reference_or_gps',)))
            try: w=vector(s.angular_velocity_rad_s); a=vector(s.acceleration_m_s2)
            except (ValueError,TypeError):
                self.imu.clear(); self.poses.clear(); self.last_sample=None
                return self._emit(InitializationReport(now,False,('invalid_imu_sample',),{},None,None,None,None,None,self.segment,('no_reference_or_gps',)))
            self.imu.append((s.timestamp_ns,w,a)); self.last_sample=s.timestamp_ns
        if now-self.last_sample>c['max_imu_gap_ns']:
            self.imu.clear(); self.poses.clear(); self.last_sample=None
            return self._emit(InitializationReport(now,False,('imu_gap_to_decision',),{},None,None,None,None,None,self.segment,('no_reference_or_gps',)))
        self.poses.append((now,pose))
        while self.imu and self.imu[0][0]<now-c['window_ns']: self.imu.popleft()
        while self.poses and self.poses[0][0]<now-c['window_ns']: self.poses.popleft()
        reasons=[]; metrics={'imu_samples':len(self.imu),'lidar_poses':len(self.poses)}
        if len(self.imu)<c['min_imu_samples'] or len(self.poses)<c['min_lidar_poses']:
            reasons.append('insufficient_distinct_history')
            return self._emit(InitializationReport(now,False,tuple(reasons),metrics,None,None,None,None,None,self.segment,('no_reference_or_gps',)))
        gyro=np.array([s[1] for s in self.imu]); acc=np.array([s[2] for s in self.imu]); mean_g=gyro.mean(axis=0); mean_a=acc.mean(axis=0)
        vel,spread=velocity_from_poses([(t,p[:3,3]) for t,p in self.poses])
        angular=[]
        for (ta,pa),(tb,pb) in zip(self.poses,list(self.poses)[1:]):
            dr=pa[:3,:3].T@pb[:3,:3]
            angular.append(math.acos(float(np.clip((np.trace(dr)-1)/2,-1,1)))/((tb-ta)/1e9))
        bias_prior=c['accelerometer_bias_m_s2']
        corrected=mean_a-vector((0,0,0) if bias_prior is None else bias_prior)
        gnorm=float(np.linalg.norm(corrected)); rotation=pose[:3,:3]
        metrics.update({'gyro_mean_norm_rad_s':float(np.linalg.norm(mean_g)),'gyro_std_norm_rad_s':float(np.linalg.norm(gyro.std(axis=0))),
            'accel_corrected_norm_m_s2':gnorm,'accel_std_norm_m_s2':float(np.linalg.norm(acc.std(axis=0))),
            'imu_speed_m_s':float(np.linalg.norm(vel)),'velocity_inconsistency_m_s':spread,
            'max_lidar_angular_speed_rad_s':max(angular),
            'imu_window_ns':self.imu[-1][0]-self.imu[0][0],'lidar_window_ns':self.poses[-1][0]-self.poses[0][0]})
        if metrics['gyro_mean_norm_rad_s']>c['max_gyro_mean_rad_s']: reasons.append('gyro_mean_not_stationary')
        if metrics['gyro_std_norm_rad_s']>c['max_gyro_std_rad_s']: reasons.append('gyro_variation_not_stationary')
        if abs(gnorm-c['gravity_m_s2'])>c['max_accel_norm_error_m_s2'] or metrics['accel_std_norm_m_s2']>c['max_accel_std_m_s2']: reasons.append('acceleration_not_stationary')
        if metrics['imu_speed_m_s']>c['max_stationary_speed_m_s']: reasons.append('lidar_motion_not_stationary')
        if metrics['max_lidar_angular_speed_rad_s']>c['max_lidar_angular_speed_rad_s']: reasons.append('lidar_rotation_not_stationary')
        if spread>c['max_velocity_inconsistency_m_s']: reasons.append('lidar_velocity_inconsistent')
        stationary=not reasons
        # Absolute yaw and acceleration bias cannot be recovered from a static window.
        if c['accelerometer_bias_m_s2'] is None: reasons.append('accelerometer_bias_not_supplied')
        if gnorm<1e-9: reasons.append('gravity_direction_undefined')
        gravity=None if not stationary or c['accelerometer_bias_m_s2'] is None or gnorm<1e-9 else -rotation@(corrected/gnorm)*c['gravity_m_s2']
        velocity=tuple(vel) if spread<=c['max_velocity_inconsistency_m_s'] else None
        source=c['accelerometer_bias_provenance'] or 'not_supplied'
        return self._emit(InitializationReport(now,not reasons,tuple(reasons),metrics,tuple(mean_g) if stationary else None,None if gravity is None else tuple(gravity),velocity,tuple(pose[:3,3]),tuple(tuple(x) for x in rotation),self.segment,('stationarity_is_provisional','bias_and_gravity_norm_are_assumptions','accelerometer_bias_source:'+source,'no_reference_or_gps')))

    def initialize_estimator(self,estimator,report):
        if report is not self._last_report or not report.ready or report.timestamp_ns!=self.last_decision: raise ValueError('A current validated initialization is required')
        gyro_bias=vector(report.gyro_bias_rad_s); accel_bias=vector(self.config['accelerometer_bias_m_s2'])
        estimator.initialize(report.timestamp_ns,rotation_world_from_imu=np.asarray(report.rotation_local_from_imu),
            position_m=report.position_imu_m,velocity_m_s=report.velocity_imu_m_s,gravity_world_m_s2=report.gravity_local_m_s2,
            coordinate_frame='lidar_segment_'+str(report.segment),provenance='provisional_stationary_lidar_imu_initialization')
        estimator.gyro_bias=gyro_bias; estimator.accel_bias=accel_bias
        self._last_report=None
