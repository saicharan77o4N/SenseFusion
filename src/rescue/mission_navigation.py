"""Mission-bound orchestration of navigation decisions and rescue return proposals.

No flight commands. Each assessment is a new, current-tick proposal. The caller
owns acquisition, clock synchronization and independent spatial attestations.
"""
from dataclasses import asdict
import json

from src.navigation.alternative_route import AlternativeReturnPlanner
from src.navigation.return_planner import ReturnPlanner
from src.navigation.route_validator import HazardZone, RouteValidator, SegmentStatus
from src.navigation.trajectory_cache import TrajectoryCache
from src.sensor_health import HealthState, Eligibility

from .models import InformationKind, MissionIdentity, RescueEvent, SpatialReference
from .prioritization import prioritize_incidents
from .route_integration import RescueRouteEvaluator
from .tracking import RescueTracker


class MissionNavigation:
    """One instance per replay mission and clock; advance each decision exactly once.

    Advance is the high-frequency path. Assess is an on-demand snapshot at the
    exact latest decision, not a retained route. Geometry is caller-supplied
    for each assessment and is never carried over implicitly.
    """
    def __init__(self, mission, *, mission_start_confirmed=False, tracking_config=None,
                 cache_overrides=None, return_overrides=None, validator_overrides=None,
                 ray_config=None, alternative_config=None):
        if not isinstance(mission, MissionIdentity):
            raise TypeError('Expected MissionIdentity')
        self.mission = mission
        self._cache = TrajectoryCache(overrides=cache_overrides)
        self._tracker = RescueTracker(mission, tracking_config)
        self._planner = ReturnPlanner(self._cache, overrides=return_overrides,
                                      mission_start_confirmed=mission_start_confirmed)
        self._validator = RouteValidator(overrides=validator_overrides)
        self._rescue = RescueRouteEvaluator(validator=self._validator)
        self._alternative = AlternativeReturnPlanner(alternative_config, ray_config=ray_config,
                                                     validator=self._validator)
        self._decision = None
        self._unknown = ()
        self._ever_healthy_gps = False
        self._gps_loss_latched = False
        self._gps_status = 'unknown'
        self._return_active = False
        self._trigger = None

    def _check_mission(self, mission):
        if mission != self.mission:
            raise ValueError('Mission or clock mismatch; construct a separate controller')

    def _gps_transition(self, health, now):
        if health is None or health.timestamp_ns != now:
            return 'unknown', False
        entries = [s for s in health.sensors if s.modality == 'gps' and s.decision_timestamp_ns == now]
        if len(entries) != 1:
            return 'unknown', False
        e = entries[0]
        a, f, v = e.availability, e.freshness, e.validity
        failed = (a in (HealthState.UNAVAILABLE, HealthState.FAILED) or
                  f in (HealthState.STALE, HealthState.INVALID, HealthState.FAILED) or
                  v in (HealthState.INVALID, HealthState.FAILED))
        if failed:
            if not self._ever_healthy_gps:
                return 'unavailable_before_healthy', False
            trigger = not self._gps_loss_latched
            self._gps_loss_latched = True
            return 'lost_after_healthy', trigger
        if (a == f == v == HealthState.HEALTHY and
                getattr(getattr(e, 'reliability', None), 'eligibility', None) == Eligibility.ELIGIBLE):
            self._ever_healthy_gps = True
            self._gps_loss_latched = False
            return 'healthy', False
        return 'degraded_or_recovering', False

    def advance(self, mission, decision, *, health=None, events=(), manual_return=False,
                cancel_return=False):
        """Consume a published adaptive navigation decision and same-clock events.

        Automatic return is requested once on explicit GPS loss after observed
        healthy operation. Startup absence is labeled, not treated as a loss.
        Return intent persists through recovery until explicitly cancelled.
        """
        self._check_mission(mission)
        if type(manual_return) is not bool or type(cancel_return) is not bool or (manual_return and cancel_return):
            raise ValueError('Return controls must be booleans and mutually exclusive')
        now = decision.state.timestamp_ns
        if type(now) is not int or now < 0 or (self._decision is not None and now <= self._decision.state.timestamp_ns):
            raise ValueError('Mission navigation timestamps must advance')
        batch = tuple(events)
        # Require current decision events; their evidence may be older but causal.
        # Validate the entire batch before changing cache or tracker state.
        for event in batch:
            if (not isinstance(event, RescueEvent) or event.mission != self.mission or
                    event.decision_timestamp_ns != now or any(type(e.source_timestamp_ns) is not int or
                    not 0 <= e.source_timestamp_ns <= now for e in event.evidence)):
                raise ValueError('Rescue events must match the current mission, clock and decision')
        self._cache.observe(decision)
        self._tracker.update(now, batch)
        self._decision = decision
        self._unknown = tuple(e for e in batch if e.information_kind is InformationKind.UNKNOWN)
        self._gps_status, automatic = self._gps_transition(health, now)
        if cancel_return:
            self._return_active, self._trigger = False, None
        elif manual_return or automatic:
            self._return_active = True
            self._trigger = ('manual_and_gps_failure' if manual_return and automatic else
                             'manual' if manual_return else 'gps_failure')
        return self.status()

    def resolve_incident(self, mission, decision, track_id, *, provenance):
        """Explicit caller-confirmed resolution; never infer it from missing detections."""
        self._check_mission(mission)
        if self._decision is None or decision is not self._decision:
            raise ValueError('Resolution requires the exact latest live decision')
        self._tracker.resolve(track_id, decision.state.timestamp_ns, provenance=provenance)

    def status(self):
        """Cheap dashboard state; deliberately never contains an earlier assessment."""
        now = None if self._decision is None else self._decision.state.timestamp_ns
        return dict(schema_version=1, mission=asdict(self.mission), timestamp_ns=now,
                    gps_status=self._gps_status, return_requested=self._return_active,
                    return_trigger=self._trigger, assessment_status='not_assessed_in_this_payload')

    def assess(self, mission, decision, *, primary_lidar=None, additional_lidar_observations=(),
               hazard_extents=(), coverage=(), include_ray_space=False):
        """Revalidate the current route, rescue zones and any alternative.

        Geometry must originate in this mission/clock; the existing bare LiDAR
        and coverage records carry frame/time metadata, not mission IDs. The
        caller attests this association by submitting them under `mission`.
        Ray samples NEVER become independent coverage. No cached clear result
        survives advancement of the decision. Call at a bounded report cadence.
        """
        self._check_mission(mission)
        if self._decision is None or decision is not self._decision:
            raise ValueError('Assessment requires the exact latest live decision')
        if type(include_ray_space) is not bool:
            raise ValueError('include_ray_space must be boolean')
        now = decision.state.timestamp_ns
        scans = (() if primary_lidar is None else (primary_lidar,)) + tuple(additional_lidar_observations)
        extents, coverage = tuple(hazard_extents), tuple(coverage)
        snapshot = self._tracker.snapshot()
        ref = SpatialReference.from_navigation(self.mission, decision)
        guards = []
        # The bounded tracker can evict unresolved hazards. Once any track is
        # evicted we cannot establish completeness of the mission hazard history.
        if snapshot['evicted_tracks']:
            guards.append('incident_history_evicted_hazard_coverage_withheld')
            coverage = tuple(c for c in coverage if c.kind != 'hazard')
        report = self.status()
        report.update(assessment_status='current_tick_only',
                      navigation=dict(state=asdict(decision.state), mode=decision.mode.value,
                                      active_sources=decision.active_sources, reasons=decision.reasons,
                                      provenance=decision.provenance),
                      spatial_reference=None if ref is None else asdict(ref),
                      trajectory=self._cache.to_dict(), rescue_snapshot=snapshot,
                      coverage_guard_reasons=guards, original_route=None, original_impact=None,
                      alternative=None, alternative_impact=None, preferred_candidate=None,
                      ray_space=None, provenance=('current_mission_clock', 'no_retained_clearance',
                                                  'operator_review_only', 'no_flight_command'))
        if not self._return_active:
            report['priority'] = prioritize_incidents(snapshot, now, unknown_events=self._unknown)
        else:
            route = self._planner.plan(decision, trigger=self._trigger)
            kwargs = dict(hazard_extents=extents, lidar_observations=scans, coverage=coverage,
                          unknown_events=self._unknown)
            original = self._rescue.evaluate(snapshot, route, decision, ref, **kwargs)
            impact = original['route_impact']
            report['priority'] = {k:v for k,v in original.items() if k != 'route_impact'}
            report['original_route'] = route.to_dict()
            report['original_impact'] = impact
            if impact['status'] == SegmentStatus.CLEAR.value:
                report['preferred_candidate'] = 'original'
            elif impact['status'] in (SegmentStatus.BLOCKED.value, SegmentStatus.HAZARDOUS.value) and primary_lidar is not None:
                # Reuse exactly the zones approved by the rescue evidence gate.
                # Apply the same withholding policy BEFORE search/validation.
                zones = tuple(HazardZone(**z) for z in impact['accepted_zones'])
                allowed_coverage = tuple(c for c in coverage if not impact['hazard_coverage_withheld'] or c.kind != 'hazard')
                alt = self._alternative.plan(route, decision, primary_lidar,
                    additional_lidar_observations=scans[1:], hazard_zones=zones, coverage=allowed_coverage)
                alt_payload = alt.to_dict()
                report['alternative'] = alt_payload
                if include_ray_space and alt.ray_space is not None:
                    report['ray_space'] = alt_payload['ray_space']
                alt_payload.pop('ray_space', None)
                if alt.original_validation.status.value != impact['status']:
                    alt_payload.update(status='integration_validation_disagreement', candidate=None,
                                       reasons=('original_validation_disagrees_with_rescue_gate',))
                elif alt.candidate is not None:
                    # Run the original rescue gate again on the actual detour.
                    final = self._rescue.evaluate(snapshot, alt.candidate, decision, ref, **kwargs)['route_impact']
                    report['alternative_impact'] = final
                    if final['status'] != alt.candidate_validation.status.value:
                        alt_payload.update(status='integration_validation_disagreement', candidate=None,
                                           reasons=('candidate_validation_disagrees_with_rescue_gate',))
                    elif final['status'] == SegmentStatus.CLEAR.value and alt.status == 'provisionally_clear_alternative':
                        report['preferred_candidate'] = 'alternative'
                    elif final['status'] in (SegmentStatus.BLOCKED.value, SegmentStatus.HAZARDOUS.value):
                        alt_payload.update(status='no_supported_alternative', candidate=None,
                                           reasons=('rescue_gate_rejected_candidate',))
            elif impact['status'] in (SegmentStatus.BLOCKED.value, SegmentStatus.HAZARDOUS.value):
                report['alternative'] = dict(status='no_supported_alternative', reasons=('current_primary_lidar_missing',), candidate=None)
        if include_ray_space and report['ray_space'] is None and primary_lidar is not None:
            report['ray_space'] = self._alternative.estimator.estimate(primary_lidar, decision).to_dict()
        return report

    def assess_json(self, mission, decision, **kwargs):
        return json.dumps(self.assess(mission, decision, **kwargs), allow_nan=False)
