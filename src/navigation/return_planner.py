"""Historical reverse-path candidates; no obstacle validation or flight control."""
from dataclasses import asdict, dataclass, field
from enum import Enum
import json
import math
from pathlib import Path

from src.sensor_health import HealthState


class ReturnStatus(str,Enum):
    COMPLETE='complete_candidate'
    PARTIAL='partial_segment_candidate'
    REJECTED='rejected'


@dataclass(frozen=True)
class ReturnPoint:
    position_m: tuple
    coordinate_frame: str
    position_origin: str
    segment: int | None
    position_timestamp_ns: int
    position_kind: str
    uncertainty_m: float
    sources: tuple
    waypoint_id: int | None


@dataclass(frozen=True)
class ReturnRoute:
    status: ReturnStatus
    trigger: str
    decision_timestamp_ns: int
    waypoints: tuple
    distance_m: float | None
    max_position_uncertainty_m: float | None
    reasons: tuple
    provenance: tuple
    # Live validation context. Dashboard payloads contain only the route report.
    localization_decisions: tuple = field(default=(), repr=False, compare=False)

    def to_dict(self):
        return dict(status=self.status.value, trigger=self.trigger, decision_timestamp_ns=self.decision_timestamp_ns,
                    waypoints=tuple(asdict(p) for p in self.waypoints), distance_m=self.distance_m,
                    max_position_uncertainty_m=self.max_position_uncertainty_m, reasons=self.reasons,
                    provenance=self.provenance)

    def to_json(self): return json.dumps(self.to_dict(),allow_nan=False)


class ReturnPlanner:
    def __init__(self,cache,config_path=None,*,overrides=None,mission_start_confirmed=False):
        path=Path(config_path) if config_path else Path(__file__).resolve().parents[2]/'config/return_planner.json'
        config=json.loads(path.read_text(encoding='utf-8')); config.update(overrides or {})
        maximum=config.get('max_position_uncertainty_m')
        if (config.get('schema_version')!=1 or isinstance(maximum,bool) or not isinstance(maximum,(int,float)) or
                not math.isfinite(maximum) or maximum<=0): raise ValueError('Invalid return-planner configuration')
        if type(mission_start_confirmed) is not bool: raise ValueError('Mission-start confirmation must be boolean')
        self.cache=cache; self.max_uncertainty=float(maximum); self.mission_start_confirmed=mission_start_confirmed

    def plan(self,decision,*,trigger='manual'):
        """Build a reverse candidate only from the cache's latest observed decision."""
        if trigger not in ('manual','gps_failure','manual_and_gps_failure'): raise ValueError('Invalid request trigger')
        state=decision.state; now=state.timestamp_ns
        provenance=('historical_candidate','obstacle_and_hazard_validation_required','no_flight_command',
                    'uncertainty_is_maximum_not_covariance')
        def reject(reason): return ReturnRoute(ReturnStatus.REJECTED,trigger,now,(),None,None,(reason,),provenance)
        try:
            pos=tuple(float(x) for x in state.position_m)
            if len(pos)!=3 or not all(math.isfinite(x) for x in pos): return reject('current_position_unavailable')
        except (TypeError,ValueError,OverflowError):
            return reject('current_position_unavailable')
        if state.position_timestamp_ns!=now: return reject('current_position_not_current')
        try:
            unc=float(state.position_uncertainty_m)
            if not math.isfinite(unc) or unc<0 or unc>self.max_uncertainty: return reject('current_uncertainty_unacceptable')
        except (TypeError,ValueError,OverflowError):
            return reject('current_uncertainty_unavailable')
        attachment=self.cache.attachment_for(decision)
        if attachment is None: return reject('current_decision_not_attached_to_live_cache')
        if state.position_kind=='predicted': return reject('unverified_current_prediction')
        if state.position_kind=='retained_measurement': return reject('retained_measurement_not_route_evidence')
        identity=(state.position_frame,state.position_origin,state.segment)
        if not identity[0] or not identity[1]: return reject('current_frame_or_origin_unknown')
        tail=attachment.waypoint
        if (tail.coordinate_frame,tail.position_origin,tail.segment)!=identity: return reject('current_frame_origin_or_segment_mismatch')
        points=[ReturnPoint(pos,*identity,state.position_timestamp_ns,state.position_kind,unc,tuple(decision.active_sources),None)]
        max_unc=unc
        # Cache may not have stored the current decision because of sampling.
        exact=(tail.decision_timestamp_ns==now and tail.position_timestamp_ns==state.position_timestamp_ns and tail.position_m==pos)
        if not exact:
            if state.continuity is not True: return reject('current_connection_discontinuous')
            if attachment.connection_has_noncurrent_position: return reject('noncurrent_position_in_current_connection')
            if attachment.connection_contains_prediction: return reject('unverified_prediction_in_current_connection')
            if attachment.connection_has_unknown_uncertainty: return reject('unknown_uncertainty_in_current_connection')
            pending=attachment.connection_max_uncertainty_m
            if pending is None or pending>self.max_uncertainty: return reject('current_connection_uncertainty_unacceptable')
            max_unc=max(max_unc,pending)
        by_id={w.waypoint_id:w for w in self.cache.waypoints()}; seen=set(); cursor=tail
        while True:
            if cursor.waypoint_id in seen: return reject('cyclic_predecessor_links')
            seen.add(cursor.waypoint_id)
            if (cursor.coordinate_frame,cursor.position_origin,cursor.segment)!=identity: return reject('incompatible_predecessor_frame_origin_or_segment')
            if cursor.position_timestamp_ns!=cursor.decision_timestamp_ns: return reject('waypoint_position_not_current')
            if cursor.position_kind=='retained_measurement': return reject('retained_measurement_not_route_evidence')
            if cursor.position_kind=='predicted' and not cursor.verified_return_evidence: return reject('unverified_predicted_waypoint')
            u=cursor.position_uncertainty_m
            if u is None or not math.isfinite(u) or u<0 or u>self.max_uncertainty: return reject('waypoint_uncertainty_unacceptable')
            max_unc=max(max_unc,u)
            point=ReturnPoint(cursor.position_m,cursor.coordinate_frame,cursor.position_origin,cursor.segment,
                cursor.position_timestamp_ns,cursor.position_kind,u,cursor.active_sources,cursor.waypoint_id)
            if exact and len(points)==1: points[0]=point
            else: points.append(point)
            exact=False
            if cursor.history_truncated: return reject('predecessor_evicted')
            if cursor.mission_start:
                if self.mission_start_confirmed:
                    status=ReturnStatus.COMPLETE; break
                if cursor.segment_start and cursor.path_start:
                    status=ReturnStatus.PARTIAL; break
                return reject('mission_start_not_confirmed')
            if cursor.previous_waypoint_id is None:
                if cursor.segment_start and cursor.path_start:
                    status=ReturnStatus.PARTIAL; break
                return reject('no_reachable_mission_or_segment_anchor')
            if cursor.connection_contains_prediction: return reject('unverified_prediction_in_cached_connection')
            if cursor.connection_has_noncurrent_position: return reject('noncurrent_position_in_cached_connection')
            if cursor.connection_has_unknown_uncertainty: return reject('unknown_uncertainty_in_cached_connection')
            edge_unc=cursor.connection_max_uncertainty_m
            if edge_unc is None or edge_unc>self.max_uncertainty: return reject('cached_connection_uncertainty_unacceptable')
            max_unc=max(max_unc,edge_unc)
            previous=by_id.get(cursor.previous_waypoint_id)
            if previous is None: return reject('predecessor_missing')
            if previous.decision_timestamp_ns>=cursor.decision_timestamp_ns: return reject('noncausal_predecessor')
            cursor=previous
        distance=sum(math.dist(a.position_m,b.position_m) for a,b in zip(points,points[1:]))
        reasons=() if status==ReturnStatus.COMPLETE else (('mission_start_not_confirmed',) if cursor.mission_start else ('mission_start_not_reachable_in_current_segment',))
        return ReturnRoute(status,trigger,now,tuple(points),distance,max_unc,reasons,provenance,
                           self.cache.recent_decisions())


class ReturnRouteRequests:
    """Observe each decision once; request manually or on an explicit GPS outage."""
    def __init__(self,planner): self.planner=planner; self._gps_failed=False

    def process(self,decision,health=None,*,manual=False):
        if type(manual) is not bool: raise ValueError('Manual request must be boolean')
        self.planner.cache.observe(decision)
        automatic=False
        if health is not None and health.timestamp_ns==decision.state.timestamp_ns:
            gps=[s for s in health.sensors if s.modality=='gps' and s.decision_timestamp_ns==decision.state.timestamp_ns]
            if len(gps)==1:
                entry=gps[0]; availability=entry.availability
                freshness=getattr(entry,'freshness',None); validity=getattr(entry,'validity',None)
                failed=(availability in (HealthState.UNAVAILABLE,HealthState.FAILED) or
                        freshness in (HealthState.STALE,HealthState.INVALID,HealthState.FAILED) or
                        validity in (HealthState.INVALID,HealthState.FAILED))
                if failed:
                    automatic=not self._gps_failed; self._gps_failed=True
                elif (availability==HealthState.HEALTHY and freshness==HealthState.HEALTHY and
                        validity==HealthState.HEALTHY): self._gps_failed=False
        if not (manual or automatic): return None
        trigger='manual_and_gps_failure' if manual and automatic else 'manual' if manual else 'gps_failure'
        return self.planner.plan(decision,trigger=trigger)
