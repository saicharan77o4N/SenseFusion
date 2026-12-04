"""Causal short-horizon IMU integration; assumptions are explicit and uncalibrated."""
import ast
from dataclasses import dataclass
from enum import Enum
import json
import math
from pathlib import Path
import re

import numpy as np
from src.sensor_health import Eligibility
from .lidar_odometry import OdometryStatus, valid_transform


def rotation_valid(r):
    return isinstance(r,np.ndarray) and r.shape==(3,3) and np.isfinite(r).all() and np.allclose(r.T@r,np.eye(3),atol=1e-6) and abs(np.linalg.det(r)-1)<1e-6


def vector(v):
    a=np.asarray(v,dtype=float)
    if a.shape!=(3,) or not np.isfinite(a).all(): raise ValueError('Expected finite three-vector')
    return a.copy()


def so3_exp(w):
    w=vector(w); a=float(np.linalg.norm(w)); k=np.array([[0.,-w[2],w[1]],[w[2],0.,-w[0]],[-w[1],w[0],0.]])
    if a<1e-8: return np.eye(3)+k+.5*k@k
    return np.eye(3)+(math.sin(a)/a)*k+((1-math.cos(a))/(a*a))*k@k


def quaternion_rotation(q):
    q=np.asarray(q,dtype=float)
    if q.shape!=(4,) or not np.isfinite(q).all() or not math.isclose(float(np.linalg.norm(q)),1.,abs_tol=1e-6): raise ValueError('Expected unit xyzw quaternion')
    x,y,z,w=q
    return np.array([[1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w)],
                     [2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w)],
                     [2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y)]])


@dataclass(frozen=True)
class LidarImuExtrinsic:
    # p_imu = R_imu_lidar @ p_lidar + t_imu_lidar.
    imu_from_lidar: np.ndarray
    lidar_from_imu: np.ndarray
    provenance: str


def load_extrinsic(path):
    """Load dataset child-pose entries as T_destination_source point maps.

    The dataset's ``lidar_to_imu`` entry is the pose of IMU in LiDAR,
    T_lidar_imu; its reverse entry is T_imu_lidar. This interpretation is
    independently corroborated by the Ouster sensor-frame Xacro joints.
    """
    text=Path(path).read_text(encoding='utf-8'); transforms={}
    for name in ('os1_lidar_to_os1_imu','os1_imu_to_os1_lidar'):
        match=re.search(r'^'+name+r':\s*\n\s*translation\s*:\s*(\[[^\n]+\])\s*\n\s*rotation\s*:\s*(\[[^\n]+\])',text,re.M)
        if match is None: raise ValueError('Missing named extrinsic')
        t=vector(ast.literal_eval(match.group(1))); r=quaternion_rotation(ast.literal_eval(match.group(2)))
        matrix=np.eye(4); matrix[:3,:3]=r; matrix[:3,3]=t; transforms[name]=matrix
    a=transforms['os1_lidar_to_os1_imu']; b=transforms['os1_imu_to_os1_lidar']
    if not np.allclose(a@b,np.eye(4),atol=1e-6): raise ValueError('Extrinsic directions are not inverses')
    return LidarImuExtrinsic(b,a,str(path))


def lidar_pose_to_imu(world_from_lidar,extrinsic):
    pose=np.asarray(world_from_lidar,dtype=float)
    if not valid_transform(pose): raise ValueError('Invalid LiDAR pose')
    return pose@extrinsic.lidar_from_imu


def lidar_velocity_from_imu(velocity_world,rotation_world_imu,omega_imu,extrinsic):
    """Rigid lever arm: lidar origin velocity = IMU velocity + R*(omega cross r)."""
    r=np.asarray(rotation_world_imu,dtype=float)
    if not rotation_valid(r): raise ValueError('Invalid orientation')
    return vector(velocity_world)+r@np.cross(vector(omega_imu),extrinsic.imu_from_lidar[:3,3])


class MotionStatus(str,Enum):
    UNINITIALIZED='uninitialized'
    ORIENTATION_ONLY='orientation_only'
    TRANSLATION='translation'
    UNAVAILABLE='unavailable'
    EXPIRED='expired'


@dataclass(frozen=True)
class ImuMotionState:
    timestamp_ns: int | None
    coordinate_frame: str | None
    position_m: tuple | None
    velocity_m_s: tuple | None
    rotation_world_from_imu: tuple | None
    status: MotionStatus
    reliability: float | None
    orientation_uncertainty: float
    position_uncertainty: float | None
    provenance: tuple
    reasons: tuple


@dataclass(frozen=True)
class ImuPrediction:
    decision_timestamp_ns: int
    source_timestamp_ns: int | None
    anchor_timestamp_ns: int | None
    horizon_ns: int | None
    state: ImuMotionState


class ImuMotionEstimator:
    def __init__(self,config_path=None,*,anchor_sensor_id='ouster_imu'):
        if not isinstance(anchor_sensor_id,str) or not anchor_sensor_id.strip(): raise ValueError('Invalid anchor IMU sensor identity')
        self.anchor_sensor_id=anchor_sensor_id
        path=Path(config_path) if config_path else Path(__file__).resolve().parents[2]/'config/imu_motion.json'
        self.config=json.loads(path.read_text(encoding='utf-8')); c=self.config
        if c.get('schema_version')!=1: raise ValueError('Invalid IMU motion schema')
        for k in ('max_sample_gap_ns','max_prediction_horizon_ns'):
            if type(c[k]) is not int or c[k]<=0: raise ValueError('Invalid IMU time limit')
        for k in ('max_uncertainty','orientation_uncertainty_per_s','position_uncertainty_per_s'):
            if isinstance(c[k],bool) or not isinstance(c[k],(int,float)) or not math.isfinite(c[k]) or c[k]<=0: raise ValueError('Invalid IMU uncertainty')
        self.gyro_bias=vector(c['gyro_bias_rad_s']); self.accel_bias=vector(c['accelerometer_bias_m_s2'])
        self._clear(); self._last_decision=None; self._watermark=None; self._blocked=False; self._last_lidar_anchor=None

    def _clear(self):
        self.r=None; self.p=None; self.v=None; self.gravity=None; self.time=None; self.anchor_time=None; self.last_omega=None; self.last_force=None; self.reliability=None; self.source_id=None; self.frame=None
        self.assumptions=(); self.reason='not_initialized'; self._last_batch=None

    def initialize(self,timestamp_ns,*,rotation_world_from_imu=None,position_m=None,velocity_m_s=None,gravity_world_m_s2=None,coordinate_frame=None,provenance='explicit_initialization'):
        if type(timestamp_ns) is not int or timestamp_ns<0 or (self._watermark is not None and timestamp_ns<self._watermark): raise ValueError('Invalid initialization time')
        r=np.eye(3) if rotation_world_from_imu is None else np.asarray(rotation_world_from_imu,dtype=float)
        if not rotation_valid(r): raise ValueError('Invalid initial rotation')
        supplied=(position_m is not None,velocity_m_s is not None,gravity_world_m_s2 is not None)
        if any(supplied) and not all(supplied): raise ValueError('Translation needs position, velocity and gravity')
        if all(supplied) and rotation_world_from_imu is None: raise ValueError('Translation needs explicit orientation')
        if coordinate_frame is not None and (not isinstance(coordinate_frame,str) or not coordinate_frame): raise ValueError('Invalid coordinate frame')
        self.r=r.copy(); self.p=vector(position_m) if all(supplied) else None; self.v=vector(velocity_m_s) if all(supplied) else None
        self.gravity=vector(gravity_world_m_s2) if all(supplied) else None
        self.time=timestamp_ns; self.anchor_time=timestamp_ns; self.last_omega=None; self.last_force=None; self.source_id=None
        self.frame=coordinate_frame or ('relative_imu_initial' if rotation_world_from_imu is None else 'caller_defined_local')
        self._last_batch=None
        self._watermark=timestamp_ns
        self._blocked=False
        self.assumptions=(provenance,'gyro_bias_configured','accelerometer_bias_configured',
                          'relative_orientation_without_gravity_alignment' if rotation_world_from_imu is None else 'orientation_supplied',
                          'translation_assumptions_supplied' if all(supplied) else 'translation_unobservable')
        self.reason=''

    def anchor_lidar(self,result,extrinsic,decision_timestamp_ns,*,velocity_m_s=None,gravity_world_m_s2=None):
        if (result.status != OdometryStatus.ACCEPTED or not result.continuity or result.local_pose is None or result.frame!='os1_lidar' or
            type(decision_timestamp_ns) is not int or result.timestamp_ns!=decision_timestamp_ns or
            (self._last_decision is not None and decision_timestamp_ns<self._last_decision) or
            (self._last_lidar_anchor is not None and decision_timestamp_ns<=self._last_lidar_anchor)):
            raise ValueError('LiDAR anchor must be accepted and causal at decision time')
        pose=lidar_pose_to_imu(result.local_pose,extrinsic)
        if (velocity_m_s is None)!=(gravity_world_m_s2 is None): raise ValueError('Velocity and gravity must be supplied together')
        # A causal held-sample prediction may bridge the short interval from
        # the most recent valid sample to this decision, subject to all the
        # estimator's normal gap, horizon and uncertainty limits.
        if (velocity_m_s is None and (self.time==decision_timestamp_ns or self._last_decision==decision_timestamp_ns) and
                self.frame=='lidar_segment_'+str(result.segment) and
                self.p is not None and self.v is not None and self.gravity is not None and not self._blocked):
            predicted=self.predict(decision_timestamp_ns)
            if predicted.state.status==MotionStatus.TRANSLATION and predicted.state.velocity_m_s is not None:
                velocity_m_s=predicted.state.velocity_m_s; gravity_world_m_s2=self.gravity.copy()
        self.initialize(decision_timestamp_ns,rotation_world_from_imu=pose[:3,:3],
                        position_m=pose[:3,3] if velocity_m_s is not None else None,velocity_m_s=velocity_m_s,
                        gravity_world_m_s2=gravity_world_m_s2,coordinate_frame='lidar_segment_'+str(result.segment),provenance='causal_lidar_anchor:'+str(result.segment))
        self.source_id=self.anchor_sensor_id
        self._last_lidar_anchor=decision_timestamp_ns

    def _report(self,decision,status=None,reason=None):
        horizon=None if self.anchor_time is None else decision-self.anchor_time
        unc=0. if horizon is None else max(0,horizon)/1e9*self.config['orientation_uncertainty_per_s']
        posunc=None if self.p is None else max(0,horizon)/1e9*self.config['position_uncertainty_per_s']
        status=status or (MotionStatus.UNINITIALIZED if self.r is None else MotionStatus.TRANSLATION if self.p is not None else MotionStatus.ORIENTATION_ONLY)
        usable=status in (MotionStatus.ORIENTATION_ONLY,MotionStatus.TRANSLATION)
        state=ImuMotionState(self.time,self.frame,None if self.p is None or not usable else tuple(self.p),None if self.v is None or not usable else tuple(self.v),
            None if self.r is None or not usable else tuple(tuple(float(x) for x in row) for row in self.r),status,self.reliability,unc,posunc,self.assumptions,
            (reason,) if reason else (() if not self.reason else (self.reason,)))
        return ImuPrediction(decision,self.time,self.anchor_time,horizon,state)

    def consume(self,item):
        obs=item.observation; now=obs.timestamp_ns
        if type(now) is not int or (self._last_decision is not None and now<self._last_decision): raise ValueError('Decision time must be causal integer nanoseconds')
        repeated=self._last_decision==now
        self._last_decision=now
        if (obs.imu_availability=='initializing' and not obs.imu_readings and obs.previous_scan_timestamp_ns is None and
                (self.time is None or self.time==now)):
            return self._report(now,reason='expected_initialization')
        health=getattr(item,'health',None)
        matches=[] if health is None or health.timestamp_ns!=now else [x for x in health.sensors if x.modality=='imu' and x.decision_timestamp_ns==now]
        rel=matches[0].reliability if len(matches)==1 else None
        if (rel is None or rel.eligibility!=Eligibility.ELIGIBLE or isinstance(rel.effective_score,bool) or
                not isinstance(rel.effective_score,(int,float)) or not math.isfinite(rel.effective_score) or
                not 0<rel.effective_score<=1 or obs.imu_availability!='available' or not obs.imu_readings):
            self._watermark=max([v for v in (self._watermark,now) if v is not None]); self._clear(); self._blocked=True; self.reason='imu_unavailable_or_ineligible'; return self._report(now,MotionStatus.UNAVAILABLE)
        samples=obs.imu_readings; prev=obs.previous_scan_timestamp_ns
        try:
            signature=tuple((s.sensor_id,s.timestamp_ns,tuple(s.angular_velocity_rad_s),tuple(s.acceleration_m_s2)) for s in samples)
            if repeated:
                if self._last_batch==signature and self.r is not None: return self.predict(now)
                raise ValueError('revised_repeated_decision')
            if type(prev) is not int or prev>=now: raise ValueError('invalid_batch_interval')
            stamps=[s.timestamp_ns for s in samples]
            if any(type(t) is not int or not prev<t<=now for t in stamps) or any(a>=b for a,b in zip(stamps,stamps[1:])): raise ValueError('noncausal_or_unordered_samples')
            if any(b-a>self.config['max_sample_gap_ns'] for a,b in zip([prev]+stamps,stamps+[now])): raise ValueError('imu_sample_gap')
            if any(s.sensor_id!=matches[0].sensor_id or type(s.relative_timestamp_ns) is not int or s.relative_timestamp_ns!=s.timestamp_ns-(now-obs.relative_timestamp_ns) for s in samples): raise ValueError('imu_identity_or_origin_mismatch')
            if self._watermark is not None and stamps[0]<=self._watermark: raise ValueError('duplicate_or_retained_samples')
            for s in samples: vector(s.angular_velocity_rad_s); vector(s.acceleration_m_s2)
            if self.r is None:
                if self._blocked: return self._report(now,MotionStatus.UNAVAILABLE,'explicit_reinitialization_required')
                self.initialize(stamps[0],provenance='unanchored_relative_orientation')
            if self.source_id is not None and samples[0].sensor_id!=self.source_id: raise ValueError('imu_sensor_replaced')
            self.source_id=samples[0].sensor_id; self.reliability=rel.effective_score
            for sample in samples:
                dt_ns=sample.timestamp_ns-self.time
                if dt_ns<0 or dt_ns>self.config['max_sample_gap_ns']: raise ValueError('imu_sample_gap')
                w=vector(sample.angular_velocity_rad_s)-self.gyro_bias; f=vector(sample.acceleration_m_s2)-self.accel_bias
                if dt_ns:
                    dt=dt_ns/1e9; middle=self.r@so3_exp(w*dt*.5)
                    if self.p is not None:
                        acceleration=middle@f+self.gravity
                        self.p=self.p+self.v*dt+.5*acceleration*dt*dt; self.v=self.v+acceleration*dt
                    self.r=self.r@so3_exp(w*dt)
                self.time=sample.timestamp_ns; self._watermark=sample.timestamp_ns; self.last_omega=w; self.last_force=f
            self._last_batch=signature
            if now-self.anchor_time>self.config['max_prediction_horizon_ns']:
                self._clear(); self._blocked=True; self.reason='prediction_horizon_expired'; return self._report(now,MotionStatus.EXPIRED)
            return self.predict(now)
        except (ValueError,TypeError,OverflowError):
            self._watermark=max([v for v in (self._watermark,now) if v is not None]); self._clear(); self._blocked=True; self.reason='invalid_duplicate_or_gapped_imu'; return self._report(now,MotionStatus.UNAVAILABLE)

    def predict(self,decision_timestamp_ns):
        now=decision_timestamp_ns
        if type(now) is not int or self.time is None or now<self.time: raise ValueError('Prediction timestamp must be causal')
        horizon=now-self.anchor_time; gap=now-self.time
        uncertainty=horizon/1e9*max(self.config['orientation_uncertainty_per_s'],self.config['position_uncertainty_per_s'] if self.p is not None else 0.)
        if horizon>self.config['max_prediction_horizon_ns'] or gap>self.config['max_sample_gap_ns'] or uncertainty>self.config['max_uncertainty']:
            return self._report(now,MotionStatus.EXPIRED,'horizon_gap_or_uncertainty_limit')
        if gap==0: return self._report(now)
        if self.last_omega is None or self.last_force is None: return self._report(now,MotionStatus.UNAVAILABLE,'no_causal_sample_for_extrapolation')
        dt=gap/1e9; old=(self.r,self.p,self.v,self.time)
        mid=self.r@so3_exp(self.last_omega*dt*.5)
        if self.p is not None:
            a=mid@self.last_force+self.gravity; self.p=self.p+self.v*dt+.5*a*dt*dt; self.v=self.v+a*dt
        self.r=self.r@so3_exp(self.last_omega*dt); self.time=now
        result=self._report(now,reason='last_sample_held_to_decision')
        self.r,self.p,self.v,self.time=old
        return ImuPrediction(result.decision_timestamp_ns,old[3],result.anchor_timestamp_ns,result.horizon_ns,result.state)
