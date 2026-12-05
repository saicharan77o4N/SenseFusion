"""Causal source selection and optional bounded GPS position correction."""
from dataclasses import dataclass
from enum import Enum
import json
import math
from pathlib import Path

import numpy as np
from src.sensor_health import Eligibility
from .imu_motion import ImuMotionEstimator, MotionStatus, lidar_velocity_from_imu, load_extrinsic
from .lidar_odometry import LidarOdometry, OdometryStatus
from .gps_lidar_alignment import GpsLidarAlignment
from .imu_icp import gyro_icp_initial_transform


class NavigationMode(str, Enum):
    GPS_ONLY='gps_only'
    LIDAR_ONLY='lidar_only'
    LIDAR_IMU='lidar_imu'
    GPS_PARTIAL='gps_assisted_partial'
    IMU_ONLY='imu_only'
    PARTIAL='partial_localization'
    UNAVAILABLE='unavailable'


@dataclass(frozen=True)
class NavigationState:
    timestamp_ns: int
    position_m: tuple | None
    position_frame: str | None
    position_timestamp_ns: int | None
    orientation: tuple | None
    orientation_frame: str | None
    orientation_timestamp_ns: int | None
    velocity_m_s: tuple | None
    segment: int | None
    position_uncertainty_m: float | None
    orientation_uncertainty_rad: float | None
    continuity: bool
    position_kind: str
    orientation_kind: str
    position_origin: str | None = None


@dataclass(frozen=True)
class NavigationDecision:
    state: NavigationState
    mode: NavigationMode
    active_sources: tuple
    reliability: tuple
    gps_observation: object | None
    gps_is_distinct: bool
    reasons: tuple
    provenance: tuple


class AdaptiveNavigationEngine:
    def __init__(self, *, odometry=None, imu=None, extrinsic=None, config_path=None, gps_lidar_origins_compatible=False, imu_assisted_icp=False):
        root=Path(__file__).resolve().parents[2]
        self.config=json.loads((Path(config_path) if config_path else root/'config/adaptive_navigation.json').read_text())
        if self.config.get('schema_version')!=1: raise ValueError('Invalid navigation configuration')
        for key in ('lidar_position_anchor_m','lidar_orientation_anchor_rad','lidar_position_growth_m_s','lidar_position_growth_per_m','lidar_orientation_growth_rad_s','lidar_orientation_growth_per_rad','lidar_position_registration_rmse_factor','lidar_orientation_registration_rmse_rad_per_m','gps_position_floor_m','gps_age_growth_m_s','max_position_uncertainty_m','max_orientation_uncertainty_rad'):
            v=self.config.get(key)
            if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or v<=0: raise ValueError('Invalid uncertainty configuration')
        self.odometry=odometry or LidarOdometry(); self.imu=imu or ImuMotionEstimator()
        self.extrinsic=extrinsic or load_extrinsic(root/'data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml')
        self.last_time=None; self.last_gps=None; self.last_segment=None; self.last_gps_signature=None
        self.lidar_anchor=None; self.last_published_position=None
        self.aligner=GpsLidarAlignment(origins_compatible=gps_lidar_origins_compatible)
        self.position_correction=np.zeros(3)
        if type(imu_assisted_icp) is not bool: raise ValueError('IMU-assisted ICP must be explicitly enabled')
        self.imu_assisted_icp=imu_assisted_icp

    def process(self,item):
        obs=item.observation; now=obs.timestamp_ns
        if type(now) is not int or now<0 or (self.last_time is not None and now<=self.last_time): raise ValueError('Decision timestamps must advance')
        self.last_time=now; health=item.health
        sensors={} if health is None or health.timestamp_ns!=now else {m:[s for s in health.sensors if s.modality==m and s.decision_timestamp_ns==now] for m in ('gps','lidar','imu')}
        def score(modality):
            found=sensors.get(modality,[])
            if len(found)!=1: return None
            r=found[0].reliability; value=r.effective_score
            return float(value) if r.eligibility==Eligibility.ELIGIBLE and isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) and 0<value<=1 else None
        scores={m:score(m) for m in ('gps','lidar','imu')}; reasons=[]; sources=[]
        prediction=self.imu.consume(item); predicted_omega=getattr(self.imu,'last_omega',None); prior_anchor=self.lidar_anchor
        if self.imu_assisted_icp:
            prior=gyro_icp_initial_transform(item,self.extrinsic,self.imu.gyro_bias,self.imu.config['max_sample_gap_ns'])
            odom=self.odometry.process(item,initial_transform=prior,
                initial_target_timestamp_ns=getattr(obs,'previous_scan_timestamp_ns',None),initial_guess_source='imu_rotation')
        else:
            odom=self.odometry.process(item)
        imu_icp_attempted=getattr(getattr(odom,'registration',None),'initial_guess_source',None)=='imu_rotation'
        imu_icp_used=odom.status==OdometryStatus.ACCEPTED and imu_icp_attempted
        position=orientation=velocity=None; pframe=oframe=None; pts=ots=None; pu=ou=None; segment=None; continuity=False; pk=ok='unknown'
        gps_correction_updated=False; gps_correction_applied=False; gps_correction_discarded=False
        selection=obs.gps; gps=None; distinct=False
        if scores['gps'] is not None and selection is not None and selection.reading is not None:
            g=selection.reading; h=sensors['gps'][0]
            if (type(g.timestamp_ns) is int and 0<=g.timestamp_ns<=now and h.measurement_timestamp_ns==g.timestamp_ns and selection.state in ('new','previous') and selection.age_ns==now-g.timestamp_ns and len(g.position_m)==3 and all(math.isfinite(x) for x in g.position_m) and all(isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) and x>=0 for x in (g.horizontal_std_m,g.vertical_std_m))):
                identity=(g.measurement_id,g.timestamp_ns)
                signature=(tuple(g.position_m),g.coordinate_frame,g.horizontal_std_m,g.vertical_std_m)
                if (not isinstance(g.measurement_id,str) or not g.measurement_id or (self.last_gps is not None and
                    (g.timestamp_ns<self.last_gps[1] or (g.timestamp_ns==self.last_gps[1] and (identity!=self.last_gps or signature!=self.last_gps_signature)) or
                     (g.timestamp_ns>self.last_gps[1] and g.measurement_id==self.last_gps[0])))):
                    reasons.append('revised_or_out_of_order_gps')
                else:
                    distinct=identity!=self.last_gps; self.last_gps=identity; self.last_gps_signature=signature; gps=g
            else: reasons.append('incompatible_gps_measurement')
        valid_lidar=(scores['lidar'] is not None and odom.status in (OdometryStatus.INITIALIZED,OdometryStatus.ACCEPTED) and odom.timestamp_ns==now and odom.local_pose is not None and odom.segment is not None)
        if valid_lidar:
            if self.aligner.segment!=odom.segment or not odom.continuity:
                gps_correction_discarded=bool(np.any(self.position_correction!=0))
                self.position_correction=np.zeros(3)
            self.aligner.add_lidar(now,odom.segment,odom.local_pose[:3,3],continuous=odom.continuity)
            segment=odom.segment
            pframe=oframe='lidar_segment_'+str(segment); position=tuple(odom.local_pose[:3,3]); orientation=tuple(tuple(float(x) for x in row) for row in odom.local_pose[:3,:3]); pts=ots=now
            floor_p=self.config['lidar_position_anchor_m']/scores['lidar']; floor_o=self.config['lidar_orientation_anchor_rad']/scores['lidar']
            prior=self.lidar_anchor
            if prior is not None and prior['segment']==segment and odom.continuity and odom.status==OdometryStatus.ACCEPTED:
                dt=(now-prior['time'])/1e9; delta=np.linalg.inv(prior['pose'])@odom.local_pose
                distance=float(np.linalg.norm(delta[:3,3])); angle=math.acos(float(np.clip((np.trace(delta[:3,:3])-1)/2,-1,1)))
                reg=getattr(odom,'registration',None); rmse=getattr(reg,'inlier_rmse_m',None)
                quality=rmse if isinstance(rmse,(int,float)) and math.isfinite(rmse) and rmse>=0 else self.config['lidar_position_anchor_m']
                normal_rmse=getattr(reg,'normal_rmse_m',None)
                # A gated point-to-plane fit measures residual along the
                # observed normals. Tangential beam resampling is retained in
                # the position term and the registration rejection gates.
                angular_quality=normal_rmse if isinstance(normal_rmse,(int,float)) and math.isfinite(normal_rmse) and normal_rmse>=0 else quality
                pu=max(floor_p,prior['position']+self.config['lidar_position_growth_m_s']*dt+self.config['lidar_position_growth_per_m']*distance+self.config['lidar_position_registration_rmse_factor']*quality)
                ou=max(floor_o,prior['orientation']+self.config['lidar_orientation_growth_rad_s']*dt+self.config['lidar_orientation_growth_per_rad']*angle+self.config['lidar_orientation_registration_rmse_rad_per_m']*angular_quality)
            else: pu=floor_p;ou=floor_o
            self.lidar_anchor={'segment':segment,'time':now,'pose':np.array(odom.local_pose,copy=True),'position':pu,'orientation':ou}
            self.last_segment=segment
            pk=ok='measurement_derived'; sources.append('lidar')
            if odom.status==OdometryStatus.ACCEPTED and odom.continuity:
                self.imu.anchor_lidar(odom,self.extrinsic,now)
        elif scores['imu'] is not None and prediction.state.status in (MotionStatus.ORIENTATION_ONLY,MotionStatus.TRANSLATION):
            s=prediction.state; r=np.asarray(s.rotation_world_from_imu); orientation=tuple(tuple(float(x) for x in row) for row in r@self.extrinsic.imu_from_lidar[:3,:3]); oframe=s.coordinate_frame; ots=now
            compatible_anchor=self.lidar_anchor is not None and s.coordinate_frame=='lidar_segment_'+str(self.lidar_anchor['segment'])
            ou=(self.lidar_anchor['orientation'] if compatible_anchor else self.config['lidar_orientation_anchor_rad'])+s.orientation_uncertainty; ok='predicted'; sources.append('imu')
            # A local LiDAR-frame translation is meaningful only in the
            # current uninterrupted segment.  The IMU may still retain its
            # old numerical state after a newly initialized LiDAR segment,
            # but publishing that state would bridge an unaligned gap.
            translation_compatible=(not str(s.coordinate_frame).startswith('lidar_segment_') or compatible_anchor)
            if s.status==MotionStatus.TRANSLATION and s.position_m is not None and translation_compatible:
                position=tuple(np.asarray(s.position_m)+r@self.extrinsic.imu_from_lidar[:3,3]); pframe=s.coordinate_frame; pts=now
                omega=getattr(self.imu,'last_omega',None)
                velocity=None if omega is None or s.velocity_m_s is None else tuple(lidar_velocity_from_imu(s.velocity_m_s,r,omega,self.extrinsic))
                pu=(self.lidar_anchor['position'] if compatible_anchor else self.config['lidar_position_anchor_m'])+(s.position_uncertainty or 0.); pk='predicted'
                if pframe and pframe.startswith('lidar_segment_'):
                    try: segment=int(pframe.removeprefix('lidar_segment_'))
                    except ValueError: segment=None
        if pu is not None and pu>self.config['max_position_uncertainty_m']:
            position=pframe=pts=pu=velocity=segment=None; pk='unknown';continuity=False; reasons.append('position_uncertainty_limit')
        if ou is not None and ou>self.config['max_orientation_uncertainty_rad']:
            orientation=oframe=ots=ou=None;ok='unknown';reasons.append('orientation_uncertainty_limit')
        # Evaluate independently gated IMU alternatives if the preferred LiDAR
        # component exceeded its uncertainty limit. Prediction was obtained
        # before this decision's LiDAR reanchor.
        if valid_lidar and scores['imu'] is not None and prediction.state.status in (MotionStatus.ORIENTATION_ONLY,MotionStatus.TRANSLATION):
            s=prediction.state
            anchor=prior_anchor
            compatible=anchor is not None and anchor['segment']==odom.segment and odom.continuity and s.coordinate_frame=='lidar_segment_'+str(anchor['segment'])
            if compatible and s.rotation_world_from_imu is not None:
                r=np.asarray(s.rotation_world_from_imu)
                candidate_o=anchor['orientation']+s.orientation_uncertainty
                if orientation is None and candidate_o<=self.config['max_orientation_uncertainty_rad']:
                    orientation=tuple(tuple(float(x) for x in row) for row in r@self.extrinsic.imu_from_lidar[:3,:3]);oframe=s.coordinate_frame;ots=now;ou=candidate_o;ok='predicted'
                    if 'imu' not in sources: sources.append('imu')
                if position is None and s.status==MotionStatus.TRANSLATION and s.position_m is not None:
                    candidate_p=anchor['position']+(s.position_uncertainty or 0.)
                    if candidate_p<=self.config['max_position_uncertainty_m']:
                        position=tuple(np.asarray(s.position_m)+r@self.extrinsic.imu_from_lidar[:3,3]);pframe=s.coordinate_frame;pts=now;pu=candidate_p;pk='predicted';segment=anchor['segment']
                        omega=predicted_omega
                        velocity=None if omega is None or s.velocity_m_s is None else tuple(lidar_velocity_from_imu(s.velocity_m_s,r,omega,self.extrinsic))
                        if 'imu' not in sources: sources.append('imu')
        if gps is not None:
            gps_unc=max(self.config['gps_position_floor_m'],gps.horizontal_std_m,gps.vertical_std_m)/scores['gps']+self.config['gps_age_growth_m_s']*(now-gps.timestamp_ns)/1e9
            if valid_lidar and distinct and selection.state=='new':
                had_alignment=self.aligner.alignment is not None
                admitted=self.aligner.observe(gps,decision_timestamp_ns=now,reliability=scores['gps'])
                alignment=self.aligner.alignment
                if had_alignment and alignment is None:
                    gps_correction_discarded=bool(np.any(self.position_correction!=0)) or gps_correction_discarded
                    self.position_correction=np.zeros(3)
                if admitted and alignment is not None and gps.coordinate_frame==alignment.gps_frame:
                    target=alignment.rotation.T@(np.asarray(gps.position_m)-alignment.translation)
                    innovation=target-self.aligner.poses[gps.timestamp_ns]-self.position_correction
                    norm=float(np.linalg.norm(innovation))
                    if norm<=max(.5,3*gps_unc):
                        # The rate limit bounds changes per distinct measurement;
                        # reliability and stated uncertainty reduce the gain.
                        gain=.2*scores['gps']/(1.+gps_unc)
                        step=innovation*gain; step_norm=float(np.linalg.norm(step))
                        if step_norm>.05: step*=.05/step_norm
                        self.position_correction+=step
                        gps_correction_updated=bool(np.linalg.norm(step)>1e-12)
                    else: reasons.append('gps_correction_innovation_rejected')
            if position is None and gps_unc<=self.config['max_position_uncertainty_m']:
                sources.append('gps');position=tuple(gps.position_m);pframe=gps.coordinate_frame;pts=gps.timestamp_ns
                pk='measurement' if distinct else 'retained_measurement';pu=gps_unc;segment=None;velocity=None
            elif position is not None and pframe!=gps.coordinate_frame and self.aligner.alignment is None: reasons.append('gps_and_local_frames_not_aligned')
            elif position is None: reasons.append('gps_position_uncertainty_limit')
        if (position is not None and pk in ('measurement_derived','predicted') and
                self.aligner.alignment is not None and self.aligner.segment==segment and pframe=='lidar_segment_'+str(segment)):
            position=tuple(np.asarray(position)+self.position_correction)
            if np.linalg.norm(self.position_correction)>1e-12:
                gps_correction_applied=True
                if pk=='measurement_derived': pk='corrected'
                if gps_correction_updated: sources.append('gps')
        origin='gps_simulated_reference_origin_unverified' if position is not None and gps is not None and pframe==gps.coordinate_frame else 'lidar_origin' if position is not None else None
        current=(pframe,segment,origin) if position is not None else None
        if gps_correction_discarded: reasons.append('gps_correction_discarded_alignment_invalidated')
        continuity=bool(current is not None and current==self.last_published_position and segment is not None and
                        not gps_correction_discarded and (pk=='predicted' or (valid_lidar and odom.continuity)))
        self.last_published_position=current
        sources=[s for s in sources if (s=='gps' and position is not None and (gps_correction_updated or gps is not None and pframe==gps.coordinate_frame)) or (s=='lidar' and (position is not None and pk in ('measurement_derived','corrected') or orientation is not None and ok=='measurement_derived')) or (s=='imu' and (position is not None and pk=='predicted' or orientation is not None and ok=='predicted'))]
        if imu_icp_used and 'lidar' in sources and 'imu' not in sources: sources.append('imu')
        if position is None and orientation is None: mode=NavigationMode.UNAVAILABLE
        elif 'gps' in sources: mode=NavigationMode.GPS_PARTIAL if orientation is not None else NavigationMode.GPS_ONLY
        elif 'lidar' in sources: mode=NavigationMode.LIDAR_IMU if 'imu' in sources else NavigationMode.LIDAR_ONLY
        elif 'imu' in sources: mode=NavigationMode.IMU_ONLY
        else: mode=NavigationMode.PARTIAL
        state=NavigationState(now,position,pframe,pts,orientation,oframe,ots,velocity,segment,pu,ou,continuity,pk,ok,origin)
        icp_provenance=('imu_icp_initialization_used' if imu_icp_used else 'imu_icp_initialization_attempted_rejected' if imu_icp_attempted else 'imu_icp_initialization_not_used')
        correction_provenance=('gps_correction_updated' if gps_correction_updated and gps_correction_applied else 'gps_correction_retained' if gps_correction_applied else 'no_gps_position_correction')
        return NavigationDecision(state,mode,tuple(sources),tuple(scores.items()),gps,distinct,tuple(reasons),('provisional_uncertainty','gps_alignment:'+self.aligner.reason,'gps_simulated_when_source_indicates',icp_provenance,correction_provenance))


class AdaptiveNavigationPipeline:
    def __init__(self,pipeline,engine=None):
        self.pipeline=pipeline
        try: self.engine=engine or AdaptiveNavigationEngine()
        except Exception:
            pipeline.close(); raise
    def read(self):
        item=self.pipeline.read()
        return None if item is None else self.engine.process(item)
    def close(self): self.pipeline.close()
    def __enter__(self): return self
    def __exit__(self,*args): self.close()
