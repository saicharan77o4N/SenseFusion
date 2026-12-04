"""Causal rigid alignment of explicitly co-located GPS and LiDAR origins.

Only exact timestamps are paired: there is no interpolation or use of a
future LiDAR pose. Thresholds are provisional engineering assumptions.
"""
from collections import deque
from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True)
class Alignment:
    segment: int
    gps_frame: str
    rotation: np.ndarray
    translation: np.ndarray
    rmse_m: float
    count: int


class GpsLidarAlignment:
    def __init__(self, *, origins_compatible=False, min_count=6, min_spread_m=.5,
                 min_geometry_ratio=.05, max_rmse_m=.5, max_normalized_rmse=3.,
                 max_history=200):
        if type(origins_compatible) is not bool: raise ValueError('Origin compatibility must be explicit')
        self.origins_compatible=origins_compatible
        self.min_count=min_count; self.min_spread_m=min_spread_m; self.min_geometry_ratio=min_geometry_ratio
        self.max_rmse_m=max_rmse_m; self.max_normalized_rmse=max_normalized_rmse
        self.max_history=max_history
        self.segment=None; self.poses={}; self.pairs=deque(maxlen=max_history); self.ids=set()
        self.alignment=None; self.reason='insufficient_correspondences'; self.gps_frame=None; self.last_stamp=None

    def reset(self, segment):
        self.segment=segment; self.poses.clear(); self.pairs.clear(); self.ids.clear()
        self.alignment=None; self.gps_frame=None; self.last_stamp=None; self.reason='insufficient_correspondences'

    def add_lidar(self, timestamp_ns, segment, position, *, continuous):
        if self.segment!=segment or not continuous:
            self.reset(segment)
        p=np.asarray(position,dtype=float)
        if type(timestamp_ns) is not int or p.shape!=(3,) or not np.isfinite(p).all(): raise ValueError('Invalid LiDAR position')
        self.poses[timestamp_ns]=p.copy()
        while len(self.poses)>self.max_history: del self.poses[next(iter(self.poses))]

    def observe(self, gps, *, decision_timestamp_ns, reliability):
        if not self.origins_compatible:
            self.reason='unverified_sensor_origins'; return False
        stamp=gps.timestamp_ns; identity=(gps.measurement_id,stamp)
        if (type(stamp) is not int or stamp>decision_timestamp_ns or stamp not in self.poses):
            self.reason='no_exact_causal_lidar_pose'; return False
        if identity in self.ids or any(x[0]==gps.measurement_id for x in self.ids) or (self.last_stamp is not None and stamp<=self.last_stamp):
            self.reason='duplicate_or_out_of_order_gps'; return False
        p=np.asarray(gps.position_m,dtype=float)
        h=gps.horizontal_std_m; v=gps.vertical_std_m
        if (p.shape!=(3,) or not np.isfinite(p).all() or not isinstance(gps.measurement_id,str) or not gps.measurement_id or
            not isinstance(gps.coordinate_frame,str) or not gps.coordinate_frame or
            not all(isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) and x>=0 for x in (h,v)) or
            not isinstance(reliability,(int,float)) or not math.isfinite(reliability) or not 0<reliability<=1):
            self.reason='invalid_gps'; return False
        if self.gps_frame is not None and gps.coordinate_frame!=self.gps_frame:
            self.reset(self.segment); self.reason='gps_frame_changed'; return False
        self.gps_frame=gps.coordinate_frame
        sigma=max(float(h),float(v),.05)/reliability
        if len(self.ids)>=self.max_history: self.ids.remove(min(self.ids,key=lambda x:x[1]))
        self.ids.add(identity); self.last_stamp=stamp; self.pairs.append((self.poses[stamp],p.copy(),sigma))
        # Once accepted, keep the coordinate transformation fixed. Later GPS
        # observations are innovations, not a moving coordinate frame.
        if self.alignment is not None: return True
        if len(self.pairs)<self.min_count:
            self.reason='insufficient_correspondences'; return True
        x=np.asarray([p[0] for p in self.pairs]); y=np.asarray([p[1] for p in self.pairs]); sig=np.asarray([p[2] for p in self.pairs])
        w=1./sig**2; w/=w.sum(); xm=w@x; ym=w@y; xc=x-xm; yc=y-ym
        singular=np.linalg.svd(xc*np.sqrt(w[:,None]),compute_uv=False)
        gps_singular=np.linalg.svd(yc*np.sqrt(w[:,None]),compute_uv=False)
        if (singular[0]<self.min_spread_m or gps_singular[0]<self.min_spread_m or
                singular[1]/singular[0]<self.min_geometry_ratio or gps_singular[1]/gps_singular[0]<self.min_geometry_ratio):
            self.reason='insufficient_motion_or_geometry'; return True
        u,cross_singular,vt=np.linalg.svd((xc*w[:,None]).T@yc)
        if cross_singular[0]<=0 or cross_singular[1]/cross_singular[0]<self.min_geometry_ratio**2:
            self.reason='poorly_conditioned_correspondences'; return True
        d=np.eye(3); d[-1,-1]=np.linalg.det(vt.T@u.T)
        rotation=vt.T@d@u.T; translation=ym-rotation@xm
        residual=np.linalg.norm(x@rotation.T+translation-y,axis=1)
        rmse=float(np.sqrt(np.mean(residual**2))); normalized=float(np.sqrt(np.mean((residual/sig)**2)))
        if rmse>self.max_rmse_m or normalized>self.max_normalized_rmse:
            self.reason='alignment_residual_too_large'; return True
        self.alignment=Alignment(self.segment,self.gps_frame,rotation,translation,rmse,len(self.pairs)); self.reason='accepted'
        return True
