"""Bounded, frame-aware recording of adaptive navigation decisions."""
from collections import deque
from dataclasses import asdict, dataclass, replace
import json
import math
from pathlib import Path


@dataclass(frozen=True)
class TrajectoryWaypoint:
    waypoint_id: int
    decision_timestamp_ns: int
    position_timestamp_ns: int
    position_m: tuple
    coordinate_frame: str
    position_origin: str
    segment: int | None
    position_uncertainty_m: float | None
    position_kind: str
    active_sources: tuple
    decision_provenance: tuple
    reasons: tuple
    first_valid_position: bool
    mission_start: bool
    segment_start: bool
    path_start: bool
    break_reason: str | None
    previous_waypoint_id: int | None
    history_truncated: bool
    verified_return_evidence: bool = False
    connection_contains_prediction: bool = False
    connection_max_uncertainty_m: float | None = None
    connection_has_unknown_uncertainty: bool = False
    connection_has_noncurrent_position: bool = False


@dataclass(frozen=True)
class TrajectoryAttachment:
    waypoint: TrajectoryWaypoint
    connection_contains_prediction: bool
    connection_max_uncertainty_m: float | None
    connection_has_unknown_uncertainty: bool
    connection_has_noncurrent_position: bool


class TrajectoryCache:
    """Keep immutable waypoints, never inventing links across missing evidence.

    The first valid waypoint is pinned. It is a mission-start anchor only if
    the first observed decision contains a valid position. When the
    capacity is reached, the oldest non-anchor waypoint is evicted first; if
    only anchors remain, the oldest non-mission anchor is evicted. The latest
    waypoint and mission anchor are retained, and links to evicted points are
    removed. Bounded history exposes lost anchors through truncation metadata.
    """
    def __init__(self, config_path=None, *, overrides=None):
        path=Path(config_path) if config_path else Path(__file__).resolve().parents[2]/'config/trajectory_cache.json'
        config=json.loads(path.read_text(encoding='utf-8')); config.update(overrides or {})
        # Backward-compatible defaults for existing version-1 configurations.
        config.setdefault('turn_angle_deg',35.0)
        config.setdefault('turn_min_leg_m',0.15)
        angle=config['turn_angle_deg']; leg=config['turn_min_leg_m']
        if (isinstance(angle,bool) or not isinstance(angle,(int,float)) or
                not math.isfinite(angle) or not 0<angle<=180 or
                isinstance(leg,bool) or not isinstance(leg,(int,float)) or
                not math.isfinite(leg) or leg<=0):
            raise ValueError('Invalid trajectory turn configuration')
        distance=config.get('min_distance_m'); interval=config.get('max_interval_ns'); capacity=config.get('max_waypoints')
        if (config.get('schema_version')!=1 or isinstance(distance,bool) or not isinstance(distance,(int,float)) or
                not math.isfinite(distance) or distance<=0 or type(interval) is not int or interval<=0 or
                type(capacity) is not int or capacity<2):
            raise ValueError('Invalid trajectory cache configuration')
        self.config=config; self._waypoints=[]; self._next_id=0; self._last_decision=None
        self._first_decision=None
        self._last_observed_identity=None; self._last_lidar_segment=None; self._last_recorded=None
        self._chain_open=False; self._pending_reason='mission_start'; self._last_retained_gps=None
        self._last_input=None; self._pending_predicted=False; self._pending_uncertainty=None; self._pending_unknown_uncertainty=False
        self._pending_noncurrent=False
        # Preserve actual scan-time decisions, including ticks between waypoints.
        self._recent_decisions=deque(maxlen=capacity)
        self._turn_candidate=None
        self._evicted_count=0; self._evicted_segment_anchors=0

    def _break(self,reason):
        self._chain_open=False; self._pending_reason=reason
        self._pending_predicted=False; self._pending_uncertainty=None; self._pending_unknown_uncertainty=False
        self._pending_noncurrent=False
        self._recent_decisions.clear()
        self._turn_candidate=None

    def observe(self,decision):
        """Record a due waypoint or promote a prior corner; return latest addition.

        A corner can only be recognized once its outgoing leg is observed.
        Its original decision/source timestamps are retained. No new pose is
        invented, and any current attachment retains its own evidence flags.
        """
        s=decision.state; now=s.timestamp_ns
        if type(now) is not int or now<0 or (self._last_decision is not None and now<=self._last_decision):
            raise ValueError('Trajectory decision timestamps must advance')
        if self._first_decision is None: self._first_decision=now
        self._last_decision=now; self._last_input=decision
        candidate=self._turn_candidate
        self._turn_candidate=None
        position=s.position_m; stamp=s.position_timestamp_ns; uncertainty=s.position_uncertainty_m
        try:
            valid_position=(position is not None and len(position)==3 and
                all(not isinstance(x,bool) and math.isfinite(float(x)) for x in position))
            valid_uncertainty=(uncertainty is None or (not isinstance(uncertainty,bool) and math.isfinite(float(uncertainty)) and float(uncertainty)>=0))
        except (TypeError,ValueError,OverflowError):
            valid_position=valid_uncertainty=False
        valid=(valid_position and valid_uncertainty and type(stamp) is int and 0<=stamp<=now and
               isinstance(s.position_frame,str) and bool(s.position_frame.strip()) and
               isinstance(s.position_origin,str) and bool(s.position_origin.strip()) and
               (s.segment is None or type(s.segment) is int and s.segment>=0) and
               s.position_kind in ('measurement','retained_measurement','measurement_derived','corrected','predicted'))
        if not valid:
            self._break('position_unavailable_or_invalid'); return None
        identity=(s.position_frame,s.position_origin,s.segment)
        if self._last_observed_identity is not None and identity!=self._last_observed_identity:
            self._break('frame_origin_or_segment_changed')
        elif s.continuity is not True and self._last_observed_identity is not None:
            self._break('decision_continuity_break')
        self._last_observed_identity=identity
        self._recent_decisions.append(decision)
        if stamp!=now or s.position_kind=='retained_measurement':
            self._pending_noncurrent=True
        segment_start=s.segment is not None and s.segment!=self._last_lidar_segment
        if s.segment is not None: self._last_lidar_segment=s.segment
        self._pending_predicted=self._pending_predicted or s.position_kind=='predicted'
        if uncertainty is None: self._pending_unknown_uncertainty=True
        else: self._pending_uncertainty=max(float(uncertainty),self._pending_uncertainty or 0.)
        point=tuple(float(x) for x in position)
        gps_key=(identity,stamp,point)
        if s.position_kind=='retained_measurement' and gps_key==self._last_retained_gps:
            return None
        if s.position_kind in ('measurement','retained_measurement'):
            self._last_retained_gps=gps_key
        path_start=not self._chain_open
        promoted=None
        # Only consecutive fresh measured positions can identify a corner.
        # A continuity break, missing sample or repeated retained GPS reading
        # cannot promote a point across a gap.
        eligible=(stamp==now and s.position_kind in ('measurement','measurement_derived','corrected')
                  and uncertainty is not None)
        if (not path_start and self._last_recorded is not None and eligible and
                candidate is not None and
                candidate.previous_waypoint_id==self._last_recorded.waypoint_id and
                self._is_turn(self._last_recorded.position_m,candidate.position_m,point)):
            promoted=self._append_waypoint(candidate)
            # The promoted waypoint already captures all pending evidence
            # through the preceding input. Start the new link with this input.
            self._pending_predicted=False
            self._pending_uncertainty=float(uncertainty)
            self._pending_unknown_uncertainty=False
            self._pending_noncurrent=False
        due=(path_start or self._last_recorded is None or
             math.dist(point,self._last_recorded.position_m)>=self.config['min_distance_m'] or
             now-self._last_recorded.decision_timestamp_ns>=self.config['max_interval_ns'])
        first_valid=self._next_id==0; mission_start=first_valid and now==self._first_decision
        prev=None if path_start or self._last_recorded is None else self._last_recorded.waypoint_id
        waypoint=TrajectoryWaypoint(self._next_id,now,stamp,point,s.position_frame,s.position_origin,s.segment,
            None if uncertainty is None else float(uncertainty),s.position_kind,tuple(decision.active_sources),
            tuple(decision.provenance),tuple(decision.reasons),first_valid,mission_start,segment_start,path_start,
            self._pending_reason if path_start else None,prev,False,
            connection_contains_prediction=self._pending_predicted if prev is not None else False,
            connection_max_uncertainty_m=self._pending_uncertainty if prev is not None else None,
            connection_has_unknown_uncertainty=self._pending_unknown_uncertainty if prev is not None else False,
            connection_has_noncurrent_position=prev is not None and self._pending_noncurrent)
        if not due:
            if eligible: self._turn_candidate=waypoint
            return promoted
        added=self._append_waypoint(waypoint)
        self._chain_open=True; self._pending_reason=None
        self._pending_predicted=False; self._pending_uncertainty=None; self._pending_unknown_uncertainty=False
        self._pending_noncurrent=False
        return added

    def _is_turn(self,a,b,c):
        # Compare incoming displacement from the retained point to the
        # skipped point and the next observed outgoing displacement in 3D.
        incoming=tuple(y-x for x,y in zip(a,b)); outgoing=tuple(y-x for x,y in zip(b,c))
        n1=math.hypot(*incoming); n2=math.hypot(*outgoing)
        if not (math.isfinite(n1) and math.isfinite(n2)) or min(n1,n2)<self.config['turn_min_leg_m']:
            return False
        cosine=sum((x/n1)*(y/n2) for x,y in zip(incoming,outgoing))
        return math.degrees(math.acos(max(-1.,min(1.,cosine))))>=self.config['turn_angle_deg']

    def _append_waypoint(self,waypoint):
        """Retain an already constructed record under the existing eviction rule."""
        self._next_id+=1; self._waypoints.append(waypoint); self._last_recorded=waypoint
        if len(self._waypoints)>self.config['max_waypoints']:
            evict_index=next((i for i in range(1,len(self._waypoints)-1) if not self._waypoints[i].segment_start),1)
            evicted=self._waypoints.pop(evict_index); self._evicted_count+=1
            self._evicted_segment_anchors+=int(evicted.segment_start)
            for index,w in enumerate(self._waypoints):
                if w.previous_waypoint_id==evicted.waypoint_id:
                    self._waypoints[index]=replace(w,previous_waypoint_id=None,history_truncated=True)
                    if self._last_recorded.waypoint_id==w.waypoint_id: self._last_recorded=self._waypoints[index]
                    break
        return self._last_recorded

    def waypoints(self):
        """Return a snapshot in decision order, with explicit predecessor links."""
        return tuple(self._waypoints)

    def recent_decisions(self):
        """Bounded scan-time localization history from the current continuous chain."""
        return tuple(self._recent_decisions)

    def attachment_for(self,decision):
        """Return the latest live chain attachment only for the observed decision."""
        if decision is not self._last_input or not self._chain_open or self._last_recorded is None: return None
        return TrajectoryAttachment(self._last_recorded,self._pending_predicted,self._pending_uncertainty,
                                    self._pending_unknown_uncertainty,self._pending_noncurrent)

    def to_dict(self):
        """JSON-compatible dashboard/planner snapshot; no route is inferred."""
        return {'schema_version':1,'config':dict(self.config),'first_decision_timestamp_ns':self._first_decision,
                'mission_start_position_observed':bool(self._waypoints and self._waypoints[0].mission_start),
                'evicted_waypoints':self._evicted_count,
                'evicted_segment_anchors':self._evicted_segment_anchors,
                'waypoints':[asdict(w) for w in self._waypoints]}

    def to_json(self):
        return json.dumps(self.to_dict(),allow_nan=False)


class TrajectoryCachePipeline:
    """Optional transparent wrapper for an adaptive decision pipeline."""
    def __init__(self,pipeline,cache=None):
        self.pipeline=pipeline; self.cache=cache if cache is not None else TrajectoryCache()
    def read(self):
        decision=self.pipeline.read()
        if decision is not None: self.cache.observe(decision)
        return decision
    def close(self): self.pipeline.close()
    def __enter__(self): return self
    def __exit__(self,*args): self.close()
