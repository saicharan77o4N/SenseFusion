"""Conservative spatial checks for historical route candidates, never flight clearance."""
from dataclasses import asdict, dataclass
from enum import Enum
import json
import math
from pathlib import Path

import numpy as np

from src.sensor_health import Eligibility, HealthState
from .imu_motion import rotation_valid
from .lidar_odometry import valid_transform
from .return_planner import ReturnStatus


class SegmentStatus(str,Enum):
    BLOCKED='blocked'
    HAZARDOUS='hazardous'
    CLEAR='provisionally_clear'
    UNKNOWN='unknown'


@dataclass(frozen=True)
class LocalizedSensorPose:
    timestamp_ns: int
    coordinate_frame: str
    segment: int | None
    pose_origin: str
    local_from_origin: np.ndarray
    position_uncertainty_m: float
    orientation_uncertainty_rad: float
    localization_valid: bool
    provenance: str


@dataclass(frozen=True)
class LidarEvidence:
    evidence_id: str
    scan: object
    health: object
    pose: LocalizedSensorPose
    extrinsic: object | None = None
    extrinsic_confirmed: bool = False


@dataclass(frozen=True)
class HazardZone:
    zone_id: str
    timestamp_ns: int
    coordinate_frame: str | None
    position_origin: str | None
    segment: int | None
    center_m: tuple | None
    radius_m: float
    uncertainty_m: float
    severity: str
    provenance: str
    spatially_localized: bool = False


@dataclass(frozen=True)
class SpatialCoverage:
    """Caller-attested completely observed sphere in the navigation frame.

    `obstacle` coverage must cite an accepted LiDAR evidence_id. `hazard`
    coverage must come from an independently healthy spatial monitoring source.
    Neither is inferred from LiDAR range or the absence of detections.
    """
    coverage_id: str
    kind: str
    timestamp_ns: int
    coordinate_frame: str
    position_origin: str
    segment: int | None
    center_m: tuple
    radius_m: float
    uncertainty_m: float
    evidence_id: str
    provenance: str
    fully_observed: bool = False
    source_healthy: bool = False


@dataclass(frozen=True)
class SegmentValidation:
    index: int
    start_m: tuple
    end_m: tuple
    status: SegmentStatus
    minimum_observed_clearance_m: float | None
    obstacle_coverage: float
    hazard_coverage: float
    evidence_coverage: float
    obstacle_evidence_ids: tuple
    hazard_zone_ids: tuple
    hazard_severities: tuple
    hazard_details: tuple
    coverage_ids: tuple
    reasons: tuple


@dataclass(frozen=True)
class RouteValidation:
    timestamp_ns: int
    status: SegmentStatus
    route_status: str
    segments: tuple
    blocked_segments: tuple
    minimum_observed_clearance_m: float | None
    evidence_coverage: float
    reasons: tuple
    provenance: tuple

    def to_dict(self):
        data=asdict(self); data['status']=self.status.value
        for segment in data['segments']: segment['status']=segment['status'].value
        return data

    def to_json(self): return json.dumps(self.to_dict(),allow_nan=False)


def _vector(value):
    try:
        a=np.asarray(value,dtype=float)
        return a if a.shape==(3,) and np.isfinite(a).all() else None
    except (TypeError,ValueError,OverflowError): return None


def _number(value):
    return isinstance(value,(int,float,np.integer,np.floating)) and not isinstance(value,(bool,np.bool_)) and math.isfinite(value) and value>=0


def _id(value): return isinstance(value,str) and bool(value.strip())


def _age(timestamp,now,limit): return type(timestamp) is int and 0<=timestamp<=now and now-timestamp<=limit


def _published_lidar_pose(decision, timestamp, identity):
    """Recover the published, possibly GPS-corrected pose at this scan tick."""
    if decision is None or 'lidar' not in decision.active_sources:
        return None
    state=decision.state
    if (state.timestamp_ns!=timestamp or state.position_timestamp_ns!=timestamp or
        state.orientation_timestamp_ns!=timestamp or state.orientation_frame!=state.position_frame or
        state.position_origin!='lidar_origin' or state.segment is None or
        (state.position_frame,state.position_origin,state.segment)!=identity or
        state.position_kind not in ('measurement_derived','corrected') or state.orientation_kind!='measurement_derived' or
        not _number(state.position_uncertainty_m) or not _number(state.orientation_uncertainty_rad)):
        return None
    rotation=np.asarray(state.orientation,dtype=float)
    position=_vector(state.position_m)
    if not rotation_valid(rotation) or position is None:
        return None
    transform=np.eye(4)
    transform[:3,:3]=rotation
    transform[:3,3]=position
    return transform


def _distance_to_segment(points,a,b):
    delta=b-a; length2=float(delta@delta)
    if length2<1e-18: return np.linalg.norm(points-a,axis=1)
    x=np.clip((points-a)@delta/length2,0.,1.)
    return np.linalg.norm(points-(a+x[:,None]*delta),axis=1)


def _coverage_fraction(a,b,spheres,margin):
    """Exact union of line intervals whose margin-balls fit inside spheres."""
    d=b-a; length2=float(d@d); intervals=[]
    for center,radius in spheres:
        r=radius-margin
        if r<0: continue
        if length2<1e-18:
            if np.linalg.norm(a-center)<=r: return 1.
            continue
        v=a-center; middle=-float(v@d)/length2
        discriminant=middle**2-(float(v@v)-r*r)/length2
        if discriminant<0: continue
        half=math.sqrt(max(0.,discriminant)); lo=max(0.,middle-half); hi=min(1.,middle+half)
        if hi>=lo: intervals.append((lo,hi))
    if not intervals: return 0.
    intervals.sort(); start,end=intervals[0]; total=0.
    for lo,hi in intervals[1:]:
        if lo<=end: end=max(end,hi)
        else: total+=end-start; start,end=lo,hi
    return min(1.,max(0.,total+end-start))


class RouteValidator:
    def __init__(self,config_path=None,*,overrides=None):
        path=Path(config_path) if config_path else Path(__file__).resolve().parents[2]/'config/route_validation.json'
        c=json.loads(path.read_text(encoding='utf-8')); c.update(overrides or {})
        if (c.get('schema_version')!=1 or not _number(c.get('clearance_margin_m')) or c['clearance_margin_m']<=0 or
            any(type(c.get(k)) is not int or c[k]<=0 for k in ('max_lidar_age_ns','max_hazard_age_ns','max_coverage_age_ns','max_lidar_points'))):
            raise ValueError('Invalid route-validation configuration')
        self.config=c

    def _lidar(self,evidence,now,identity,decisions):
        try:
            scan=evidence.scan; pose=evidence.pose; health=evidence.health; timestamp=scan.timestamp_ns
            if not _id(evidence.evidence_id) or not _id(pose.provenance): return None,'lidar_provenance_missing'
            if not _age(timestamp,now,self.config['max_lidar_age_ns']): return None,'lidar_stale_or_future'
            if (pose.localization_valid is not True or pose.timestamp_ns!=timestamp or
                (pose.coordinate_frame,'lidar_origin',pose.segment)!=identity or
                not _number(pose.position_uncertainty_m) or not _number(pose.orientation_uncertainty_rad)):
                return None,'lidar_pose_unavailable_or_incompatible'
            transform=np.asarray(pose.local_from_origin,dtype=float)
            if not valid_transform(transform) or scan.coordinate_frame!='os1_lidar': return None,'lidar_frame_or_pose_invalid'
            imu_from_lidar=None
            if pose.pose_origin=='imu_origin':
                if evidence.extrinsic_confirmed is not True or evidence.extrinsic is None: return None,'extrinsic_unconfirmed'
                a=np.asarray(evidence.extrinsic.imu_from_lidar,dtype=float); b=np.asarray(evidence.extrinsic.lidar_from_imu,dtype=float)
                if not valid_transform(a) or not valid_transform(b) or not np.allclose(a@b,np.eye(4),atol=1e-6): return None,'extrinsic_invalid'
                transform=transform@a; imu_from_lidar=a
            elif pose.pose_origin!='lidar_origin': return None,'unsupported_pose_origin'
            decision=decisions.get(timestamp)
            published=_published_lidar_pose(decision,timestamp,identity)
            if published is None: return None,'scan_time_navigation_pose_unavailable'
            # Same estimate in two representations. Allow only numerical roundoff.
            if not np.allclose(transform,published,rtol=0,atol=1e-8):
                return None,'lidar_pose_disagrees_with_navigation'
            if health is None or health.timestamp_ns!=timestamp: return None,'lidar_health_mismatch'
            sensors=[s for s in health.sensors if s.modality=='lidar' and s.decision_timestamp_ns==timestamp]
            if len(sensors)!=1: return None,'lidar_health_mismatch'
            s=sensors[0]; r=s.reliability
            if (s.sensor_id!=scan.sensor_id or s.measurement_timestamp_ns!=timestamp or r.eligibility!=Eligibility.ELIGIBLE or
                not _number(r.effective_score) or not 0<r.effective_score<=1 or s.availability!=HealthState.HEALTHY or
                s.freshness!=HealthState.HEALTHY or s.validity!=HealthState.HEALTHY or
                s.signal_quality!=HealthState.HEALTHY or s.temporal_stability!=HealthState.HEALTHY):
                return None,'lidar_health_ineligible'
            points=scan.xyz
            if (not isinstance(points,np.ndarray) or points.ndim!=2 or points.shape[1]!=3 or len(points)==0 or
                len(points)!=scan.point_count or
                len(points)>self.config['max_lidar_points'] or not (np.issubdtype(points.dtype,np.floating) or np.issubdtype(points.dtype,np.integer)) or
                not np.isfinite(points).all()): return None,'lidar_points_invalid_or_excessive'
            points=np.asarray(points[np.any(points!=0,axis=1)],dtype=float)
            if not len(points): return None,'lidar_no_returns'
            radii=np.linalg.norm(points if imu_from_lidar is None else points@imu_from_lidar[:3,:3].T+imu_from_lidar[:3,3],axis=1)
            transformed=points@published[:3,:3].T+published[:3,3]
            orientation_bound=2*radii*np.sin(min(float(pose.orientation_uncertainty_rad),math.pi)/2)
            bounds=orientation_bound+float(pose.position_uncertainty_m)
            state=decision.state
            nav_bound=state.position_uncertainty_m+2*np.linalg.norm(points,axis=1)*np.sin(min(state.orientation_uncertainty_rad,math.pi)/2)
            bounds=np.maximum(bounds,nav_bound)
            return (transformed,bounds),None
        except (AttributeError,TypeError,ValueError,OverflowError,IndexError): return None,'lidar_evidence_invalid'

    def validate(self,route,decision,now,*,lidar_observations=(),hazard_zones=(),coverage=()):
        if type(now) is not int or now<0: raise ValueError('Validation timestamp must be nonnegative integer nanoseconds')
        provenance=('historical_route_candidate','provisional_evidence','not_collision_free_or_safe','no_flight_command')
        def unknown(reason): return RouteValidation(now,SegmentStatus.UNKNOWN,getattr(getattr(route,'status',None),'value','invalid'),(),(),None,0.,(reason,),provenance)
        if (route.status not in (ReturnStatus.COMPLETE,ReturnStatus.PARTIAL) or len(route.waypoints)<2): return unknown('route_missing_or_degenerate')
        if not route.localization_decisions or route.localization_decisions[-1] is not decision:
            return unknown('current_decision_did_not_qualify_route')
        state=decision.state
        if (route.decision_timestamp_ns!=now or state.timestamp_ns!=now or state.position_timestamp_ns!=now or
            state.position_m is None or _vector(state.position_m) is None): return unknown('current_localization_unavailable_or_stale')
        first=route.waypoints[0]; identity=(first.coordinate_frame,first.position_origin,first.segment)
        if ((state.position_frame,state.position_origin,state.segment)!=identity or first.position_timestamp_ns!=now or _vector(first.position_m) is None or
            not np.allclose(state.position_m,first.position_m,rtol=0,atol=1e-9) or
            any((p.coordinate_frame,p.position_origin,p.segment)!=identity or _vector(p.position_m) is None or not _number(p.uncertainty_m) or type(p.position_timestamp_ns) is not int or not 0<=p.position_timestamp_ns<=now for p in route.waypoints) or
            not _number(route.max_position_uncertainty_m) or not _number(state.position_uncertainty_m)):
            return unknown('localization_or_route_frame_incompatible')
        margin=self.config['clearance_margin_m']+max([float(route.max_position_uncertainty_m),float(state.position_uncertainty_m)]+[float(p.uncertainty_m) for p in route.waypoints])
        decisions={d.state.timestamp_ns:d for d in route.localization_decisions}
        invalid=[]; scans=[]; scan_times={}; seen_ids=set(); duplicates=set()
        for evidence in lidar_observations:
            evidence_id=getattr(evidence,'evidence_id',None)
            if _id(evidence_id):
                if evidence_id in seen_ids: duplicates.add(evidence_id)
                seen_ids.add(evidence_id)
            result,reason=self._lidar(evidence,now,identity,decisions)
            if reason: invalid.append(reason)
            else:
                scans.append((evidence_id,result))
                scan_times[evidence_id]=evidence.scan.timestamp_ns
        if duplicates:
            invalid.append('duplicate_lidar_evidence_id')
            for evidence_id in duplicates: scan_times.pop(evidence_id,None)
        if not scans: invalid.append('no_eligible_lidar_evidence')
        hazards=[]
        for zone in hazard_zones:
            center=_vector(zone.center_m)
            if (zone.spatially_localized is not True or not _id(zone.zone_id) or not _id(zone.provenance) or center is None or
                (zone.coordinate_frame,zone.position_origin,zone.segment)!=identity or not _age(zone.timestamp_ns,now,self.config['max_hazard_age_ns']) or
                not _number(zone.radius_m) or not _number(zone.uncertainty_m) or zone.severity not in ('low','medium','high','critical')):
                invalid.append('hazard_unlocalized_stale_or_incompatible'); continue
            hazards.append((zone,center))
        regions={'obstacle':[],'hazard':[]}; coverage_ids=[]
        for c in coverage:
            center=_vector(c.center_m)
            if (c.kind not in regions or c.fully_observed is not True or c.source_healthy is not True or not _id(c.coverage_id) or not _id(c.provenance) or not _id(c.evidence_id) or
                (c.coordinate_frame,c.position_origin,c.segment)!=identity or not _age(c.timestamp_ns,now,self.config['max_coverage_age_ns']) or
                center is None or not _number(c.radius_m) or not _number(c.uncertainty_m) or
                (c.kind=='obstacle' and scan_times.get(c.evidence_id)!=c.timestamp_ns)):
                invalid.append('coverage_unavailable_stale_or_incompatible'); continue
            regions[c.kind].append((center,float(c.radius_m)-float(c.uncertainty_m))); coverage_ids.append(c.coverage_id)
        segments=[]
        for i,(start,end) in enumerate(zip(route.waypoints,route.waypoints[1:])):
            a=np.asarray(start.position_m,dtype=float); b=np.asarray(end.position_m,dtype=float)
            nearest=None; blocked=[]
            for evidence_id,(points,bounds) in scans:
                distances=_distance_to_segment(points,a,b); minimum=float(np.min(distances))
                nearest=minimum if nearest is None else min(nearest,minimum)
                if np.any(distances<=margin+bounds): blocked.append(evidence_id)
            matching=[]
            for zone,center in hazards:
                distance=float(_distance_to_segment(center[None,:],a,b)[0])
                if distance<=margin+zone.radius_m+zone.uncertainty_m: matching.append(zone)
            obstacle_fraction=_coverage_fraction(a,b,regions['obstacle'],margin)
            hazard_fraction=_coverage_fraction(a,b,regions['hazard'],margin)
            if blocked: status=SegmentStatus.BLOCKED
            elif matching: status=SegmentStatus.HAZARDOUS
            elif invalid or obstacle_fraction<1. or hazard_fraction<1.: status=SegmentStatus.UNKNOWN
            else: status=SegmentStatus.CLEAR
            reasons=tuple(sorted(set(invalid+(['obstacle_coverage_incomplete'] if obstacle_fraction<1. else [])+
                                      (['hazard_coverage_incomplete'] if hazard_fraction<1. else []))))
            segments.append(SegmentValidation(i,tuple(a),tuple(b),status,nearest,obstacle_fraction,hazard_fraction,
                min(obstacle_fraction,hazard_fraction),tuple(sorted(set(blocked))),tuple(z.zone_id for z in matching),
                tuple(z.severity for z in matching),tuple({'zone_id':z.zone_id,'timestamp_ns':z.timestamp_ns,
                    'uncertainty_m':z.uncertainty_m,'radius_m':z.radius_m,'severity':z.severity,
                    'provenance':z.provenance} for z in matching),tuple(coverage_ids),reasons))
        overall=next((s for s in (SegmentStatus.BLOCKED,SegmentStatus.HAZARDOUS,SegmentStatus.UNKNOWN) if any(x.status==s for x in segments)),SegmentStatus.CLEAR)
        clearances=[x.minimum_observed_clearance_m for x in segments if x.minimum_observed_clearance_m is not None]
        return RouteValidation(now,overall,route.status.value,tuple(segments),tuple(x.index for x in segments if x.status==SegmentStatus.BLOCKED),
            min(clearances) if clearances else None,min(x.evidence_coverage for x in segments),tuple(sorted(set(invalid))),provenance)
