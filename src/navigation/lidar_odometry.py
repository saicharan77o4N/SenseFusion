"""Causal scan-to-scan ICP; local segments have no cross-gap alignment."""
from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import math
from pathlib import Path
import time

import numpy as np
import open3d as o3d
from src.sensor_health import Eligibility, HealthState


class OdometryStatus(str,Enum):
    INITIALIZED='initialized'
    ACCEPTED='accepted'
    REPEATED='repeated'
    REJECTED='rejected'


@dataclass(frozen=True)
class PreprocessedCloud:
    sensor_id: str
    scan_id: str
    timestamp_ns: int
    frame: str
    provenance: dict
    input_points: int
    finite_nonzero_points: int
    downsampled_points: int
    geometry_eigenvalues: tuple
    status: str
    reason: str
    latency_ms: float
    cloud: object


@dataclass(frozen=True)
class RegistrationResult:
    source_timestamp_ns: int
    target_timestamp_ns: int
    source_frame: str
    target_frame: str
    method: str
    source_to_target: np.ndarray | None
    fitness: float | None
    inlier_rmse_m: float | None
    correspondences: int
    translation_m: float | None
    rotation_rad: float | None
    latency_ms: float
    status: str
    reason: str
    source_sensor_id: str = ''
    target_sensor_id: str = ''
    source_scan_id: str = ''
    target_scan_id: str = ''
    source_provenance: dict | None = None
    target_provenance: dict | None = None
    initial_guess_source: str = 'identity'
    normal_rmse_m: float | None = None
    normal_geometry_ratio: float | None = None


@dataclass(frozen=True)
class OdometryResult:
    timestamp_ns: int
    sensor_id: str | None
    scan_id: str | None
    frame: str | None
    status: OdometryStatus
    reason: str
    segment: int | None
    local_pose: np.ndarray | None
    continuity: bool
    sensor_reliability: float | None
    preprocessing: PreprocessedCloud | None
    registration: RegistrationResult | None
    provenance: dict


def valid_transform(t):
    if not isinstance(t,np.ndarray) or t.shape!=(4,4) or not np.isfinite(t).all(): return False
    r=t[:3,:3]
    return bool(np.allclose(t[3],(0,0,0,1),atol=1e-6) and np.allclose(r.T@r,np.eye(3),atol=1e-4) and abs(np.linalg.det(r)-1)<1e-4)


def point_to_plane_diagnostics(source_points, target_points, normals, correspondences, transform):
    """Residual along target normals and conditioning of the local 6-DoF Jacobian."""
    source, target = np.asarray(correspondences).T
    predicted = np.asarray(source_points)[source] @ transform[:3, :3].T + transform[:3, 3]
    matched = np.asarray(target_points)[target]
    directions = np.asarray(normals)[target]
    center = predicted.mean(axis=0)
    lever = predicted - center
    scale = np.sqrt(np.mean(np.sum(lever ** 2, axis=1)))
    if not np.isfinite(scale) or scale <= 1e-9:
        return None, 0.
    jacobian = np.column_stack((np.cross(lever / scale, directions), directions))
    spectrum = np.linalg.svd(jacobian, compute_uv=False)
    residual = np.sum((predicted - matched) * directions, axis=1)
    ratio = float(spectrum[-1] / spectrum[0]) if len(spectrum) == 6 and spectrum[0] > 0 else 0.
    return float(np.sqrt(np.mean(residual ** 2))), ratio


class LidarOdometry:
    def __init__(self,config_path=None,*,overrides=None):
        path=Path(config_path) if config_path else Path(__file__).resolve().parents[2]/'config/lidar_odometry.json'
        c=json.loads(path.read_text(encoding='utf-8')); c.update(overrides or {}); self.config=c
        if c.get('schema_version')!=1 or c['method'] not in ('point_to_point','point_to_plane'): raise ValueError('Invalid ICP configuration')
        for k in ('voxel_size_m','max_correspondence_m','min_geometry_variance_m2','normal_radius_m','max_rmse_m','max_translation_m','max_rotation_rad'):
            if isinstance(c[k],bool) or not isinstance(c[k],(int,float)) or not math.isfinite(c[k]) or c[k]<=0: raise ValueError('Invalid ICP threshold')
        if not isinstance(c['min_fitness'],(int,float)) or isinstance(c['min_fitness'],bool) or not 0<=c['min_fitness']<=1: raise ValueError('Invalid fitness threshold')
        normal_gate = c.get('min_point_to_plane_geometry_ratio')
        if normal_gate is not None and (c['method'] != 'point_to_plane' or type(normal_gate) not in (int, float)
                                        or not 0 < normal_gate < 1):
            raise ValueError('Invalid point-to-plane observability threshold')
        for k in ('min_points','normal_max_neighbors','max_iterations','max_interval_ns'):
            if type(c[k]) is not int or c[k]<=0: raise ValueError('Invalid ICP integer threshold')
        self._previous=None; self._pose=None; self._segment=-1; self._last_time=None; self._identity=None; self._last_digest=None

    def preprocess(self,scan):
        start=time.perf_counter_ns(); xyz=scan.xyz; c=self.config
        if not isinstance(xyz,np.ndarray) or xyz.ndim!=2 or xyz.shape[1]!=3 or not (np.issubdtype(xyz.dtype,np.floating) or np.issubdtype(xyz.dtype,np.integer)):
            return PreprocessedCloud(scan.sensor_id,scan.scan_id,scan.timestamp_ns,scan.coordinate_frame,dict(scan.provenance),0,0,0,(), 'invalid','invalid_xyz',(time.perf_counter_ns()-start)/1e6,None)
        mask=np.isfinite(xyz).all(axis=1)&np.any(xyz!=0,axis=1); points=np.asarray(xyz[mask],dtype=np.float64).copy()
        cloud=o3d.geometry.PointCloud(); cloud.points=o3d.utility.Vector3dVector(points)
        cloud=cloud.voxel_down_sample(c['voxel_size_m']); down=np.asarray(cloud.points)
        eigen=tuple(float(x) for x in np.linalg.eigvalsh(np.cov(down,rowvar=False))) if len(down)>=3 else ()
        reason='insufficient_points' if len(down)<c['min_points'] else 'insufficient_geometry' if len(eigen)!=3 or not all(math.isfinite(x) for x in eigen) or eigen[1]<c['min_geometry_variance_m2'] else ''
        if not reason and c['method']=='point_to_plane':
            cloud.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=c['normal_radius_m'],max_nn=c['normal_max_neighbors']))
        return PreprocessedCloud(scan.sensor_id,scan.scan_id,scan.timestamp_ns,scan.coordinate_frame,dict(scan.provenance),len(xyz),len(points),len(down),eigen,'rejected' if reason else 'ready',reason,(time.perf_counter_ns()-start)/1e6,cloud)

    def register(self,source,target,initial_transform=None,*,initial_guess_source='provided'):
        if initial_transform is None:
            initial=np.eye(4); initial_guess_source='identity'
        else:
            if not valid_transform(initial_transform): raise ValueError('Invalid initial rigid transformation')
            initial=initial_transform.copy()
            if initial_guess_source not in ('provided','imu_rotation'): raise ValueError('Invalid initial guess source')
        start=time.perf_counter_ns(); c=self.config
        try:
            estimation=(o3d.pipelines.registration.TransformationEstimationPointToPoint() if c['method']=='point_to_point' else o3d.pipelines.registration.TransformationEstimationPointToPlane())
            result=o3d.pipelines.registration.registration_icp(source.cloud,target.cloud,c['max_correspondence_m'],initial,estimation,o3d.pipelines.registration.ICPConvergenceCriteria(max_iteration=c['max_iterations']))
            t=np.asarray(result.transformation).copy(); fitness=float(result.fitness); rmse=float(result.inlier_rmse); count=len(result.correspondence_set)
            valid=valid_transform(t) and math.isfinite(fitness) and 0<=fitness<=1 and math.isfinite(rmse) and rmse>=0
            trans=float(np.linalg.norm(t[:3,3])) if valid else None
            angle=float(math.acos(np.clip((np.trace(t[:3,:3])-1)/2,-1,1))) if valid else None
            reason=('invalid_transform' if not valid else 'insufficient_overlap' if count<c['min_points'] or fitness<c['min_fitness'] else 'excessive_rmse' if rmse>c['max_rmse_m'] else 'implausible_motion' if trans>c['max_translation_m'] or angle>c['max_rotation_rad'] else '')
            normal_rmse = normal_ratio = None
            if not reason and (gate := c.get('min_point_to_plane_geometry_ratio')) is not None:
                normal_rmse, normal_ratio = point_to_plane_diagnostics(
                    source.cloud.points, target.cloud.points, target.cloud.normals, result.correspondence_set, t)
                if normal_rmse is None or not math.isfinite(normal_rmse) or not normal_ratio >= gate:
                    reason = 'ill_conditioned_point_to_plane_geometry'
            return RegistrationResult(source.timestamp_ns,target.timestamp_ns,source.frame,target.frame,c['method'],t if valid else None,fitness,rmse,count,trans,angle,(time.perf_counter_ns()-start)/1e6,'rejected' if reason else 'accepted',reason,source.sensor_id,target.sensor_id,source.scan_id,target.scan_id,source.provenance,target.provenance,initial_guess_source,normal_rmse,normal_ratio)
        except Exception as exc:
            return RegistrationResult(source.timestamp_ns,target.timestamp_ns,source.frame,target.frame,c['method'],None,None,None,0,None,None,(time.perf_counter_ns()-start)/1e6,'rejected','registration_error:'+type(exc).__name__,source.sensor_id,target.sensor_id,source.scan_id,target.scan_id,source.provenance,target.provenance,initial_guess_source)

    def process(self,item,*,initial_transform=None,initial_target_timestamp_ns=None,initial_guess_source='provided'):
        if initial_transform is not None and not valid_transform(initial_transform): raise ValueError('Invalid initial rigid transformation')
        obs=item.observation; now=obs.timestamp_ns; scan=obs.lidar
        if type(now) is not int: raise ValueError('Decision timestamp must be integer nanoseconds')
        health=getattr(item,'health',None)
        lidar=[] if health is None or health.timestamp_ns!=now else [s for s in health.sensors if s.modality=='lidar' and s.decision_timestamp_ns==now]
        rel=lidar[0].reliability if len(lidar)==1 else None
        score=rel.effective_score if rel else None
        def reject(reason):
            self._previous=None; self._pose=None
            return OdometryResult(now,getattr(scan,'sensor_id',None),getattr(scan,'scan_id',None),getattr(scan,'coordinate_frame',None),OdometryStatus.REJECTED,reason,None,None,False,score,None,None,dict(getattr(scan,'provenance',{}) or {}))
        if self._last_time is not None and now<self._last_time: return reject('out_of_order_decision')
        self._last_time=now
        if scan is None or rel is None or rel.eligibility!=Eligibility.ELIGIBLE or score is None or score<=0: return reject('lidar_not_eligible')
        if len(lidar)!=1 or lidar[0].sensor_id!=scan.sensor_id or type(scan.timestamp_ns) is not int or lidar[0].measurement_timestamp_ns!=scan.timestamp_ns or scan.timestamp_ns!=now: return reject('incompatible_or_stale_scan')
        if not isinstance(scan.xyz,np.ndarray): return reject('invalid_xyz')
        digest=hashlib.blake2b(np.ascontiguousarray(scan.xyz).view(np.uint8),digest_size=16).digest()
        identity=(scan.sensor_id,scan.scan_id,scan.timestamp_ns,scan.coordinate_frame)
        if self._identity is not None and scan.timestamp_ns<=self._identity[2]:
            if identity==self._identity and digest==self._last_digest:
                if self._pose is None: return reject('previous_measurement_rejected')
                return OdometryResult(now,scan.sensor_id,scan.scan_id,scan.coordinate_frame,OdometryStatus.REPEATED,'same_measurement',self._segment,self._pose.copy(),False,score,None,None,dict(scan.provenance))
            return reject('out_of_order_or_revised_scan')
        same_content=(self._identity is not None and scan.sensor_id==self._identity[0] and
                      scan.coordinate_frame==self._identity[3] and digest==self._last_digest)
        self._identity=identity; self._last_digest=digest
        if lidar[0].temporal_stability==HealthState.DEGRADED or same_content:
            return reject('ambiguous_repeated_scan_content')
        try:
            pre=self.preprocess(scan)
        except (ValueError,TypeError,RuntimeError,ArithmeticError,np.linalg.LinAlgError):
            return reject('preprocessing_error')
        if pre.status!='ready':
            self._previous=None; self._pose=None
            return OdometryResult(now,scan.sensor_id,scan.scan_id,scan.coordinate_frame,OdometryStatus.REJECTED,pre.reason,None,None,False,score,pre,None,dict(scan.provenance))
        if self._previous is not None and (scan.sensor_id!=self._previous.sensor_id or scan.coordinate_frame!=self._previous.frame or scan.timestamp_ns-self._previous.timestamp_ns>self.config['max_interval_ns']): self._previous=None; self._pose=None
        if self._previous is None:
            self._segment+=1; self._previous=pre; self._pose=np.eye(4)
            return OdometryResult(now,scan.sensor_id,scan.scan_id,scan.coordinate_frame,OdometryStatus.INITIALIZED,'new_local_segment',self._segment,self._pose.copy(),False,score,pre,None,dict(scan.provenance))
        # A prior is usable only for the exact source/target scan interval.
        if initial_transform is not None and initial_target_timestamp_ns==self._previous.timestamp_ns:
            reg=self.register(pre,self._previous,initial_transform,initial_guess_source=initial_guess_source)
        else:
            reg=self.register(pre,self._previous)
        if reg.status!='accepted':
            self._previous=None; self._pose=None
            return OdometryResult(now,scan.sensor_id,scan.scan_id,scan.coordinate_frame,OdometryStatus.REJECTED,reg.reason,None,None,False,score,pre,reg,dict(scan.provenance))
        self._pose=self._pose@reg.source_to_target; self._previous=pre
        return OdometryResult(now,scan.sensor_id,scan.scan_id,scan.coordinate_frame,OdometryStatus.ACCEPTED,'',self._segment,self._pose.copy(),True,score,pre,reg,dict(scan.provenance))


class LidarOdometryPipeline:
    def __init__(self, navigation, odometry=None): self.navigation=navigation; self.odometry=odometry or LidarOdometry()
    def read(self):
        item=self.navigation.read()
        return None if item is None else (item,self.odometry.process(item))
    def close(self): self.navigation.close()
    def __enter__(self): return self
    def __exit__(self,*args): self.close()
