"""Bounded simulator waypoint preview with fresh route validation on every move."""
from dataclasses import asdict, replace
import math

from .return_planner import ReturnPlanner, ReturnStatus
from .route_validator import RouteValidator, SegmentStatus


class VirtualReturn:
    """Advance a simulated position target; the caller supplies each measured pose.

    Coverage must come from the caller's independent survey. The preview never
    reads environment geometry and never issues a real flight command.
    """

    def __init__(self, *, speed_m_s=0.5):
        if not math.isfinite(speed_m_s) or not 0 < speed_m_s <= 1.0:
            raise ValueError('Virtual return speed must be within (0, 1] m/s')
        self.speed = speed_m_s
        self.validator = RouteValidator()
        self.uncertainty_limit = ReturnPlanner(None).max_uncertainty
        self.state = 'idle'
        self.reason = None
        self.target = None
        self.remaining_m = None
        self.estimated_position = None

    @property
    def remaining_seconds(self):
        return self.remaining_m / self.speed if self.state in ('accepted', 'executing') else None

    def _end(self, state, reason):
        self.state, self.reason, self.target = state, reason, None
        return None

    def start(self, mission, route, decision, assessment, **evidence):
        if self.state != 'idle':
            raise RuntimeError('Virtual return already evaluated')
        if not mission.synthetic or route.status is not ReturnStatus.COMPLETE or not 2 <= len(route.waypoints) <= 512:
            return self._end('rejected', 'complete_simulated_historical_route_required')
        if (assessment.get('mission') != asdict(mission) or assessment.get('timestamp_ns') != decision.state.timestamp_ns
                or assessment.get('preferred_candidate') != 'original'
                or assessment.get('original_route') != route.to_dict()
                or (assessment.get('original_impact') or {}).get('status') != SegmentStatus.CLEAR.value):
            return self._end('rejected', 'current_mission_assessment_did_not_accept_route')
        report = self.validator.validate(route, decision, decision.state.timestamp_ns, **evidence)
        if report.status is not SegmentStatus.CLEAR or not self._eligible(decision):
            return self._end('rejected', 'current_route_not_eligible')
        self._route = route
        self._remaining = list(route.waypoints[1:])
        self._last_ns = decision.state.timestamp_ns
        self._start_ns = self._last_ns
        self.estimated_position = self.target = tuple(decision.state.position_m)
        self.remaining_m = route.distance_m
        self.state = 'accepted'
        return self.target

    def _eligible(self, decision):
        state = decision.state
        uncertainty = state.position_uncertainty_m
        return (state.position_kind == 'measurement_derived' and state.position_timestamp_ns == state.timestamp_ns
                and uncertainty is not None and 0 <= uncertainty <= self.uncertainty_limit)

    def cancel(self):
        if self.state in ('accepted', 'executing'):
            self._end('cancelled', 'operator_cancelled')

    def advance(self, decision, **evidence):
        if self.state not in ('accepted', 'executing'):
            return None
        state = decision.state
        now = state.timestamp_ns
        head = self._route.waypoints[0]
        if (not 0 < now - self._last_ns <= 1_000_000_000 or now - self._start_ns > 300_000_000_000
                or not self._eligible(decision) or not state.continuity or state.position_m is None
                or (state.position_frame, state.position_origin, state.segment) !=
                   (head.coordinate_frame, head.position_origin, head.segment)
                or math.dist(state.position_m, self.target) > .25):
            return self._end('suspended', 'localization_or_execution_continuity_lost')
        pos = tuple(state.position_m)
        first = replace(head, position_m=pos, position_timestamp_ns=now,
                        uncertainty_m=state.position_uncertainty_m, waypoint_id=None)
        report = self.validator.validate(replace(self._route, decision_timestamp_ns=now,
            waypoints=(first, *self._remaining), localization_decisions=(decision,)), decision, now, **evidence)
        if report.status is not SegmentStatus.CLEAR:
            return self._end('suspended', report.status.value)
        self.estimated_position = pos
        allowance = self.speed * (now - self._last_ns) / 1e9
        self._last_ns = now
        while self._remaining and math.dist(pos, self._remaining[0].position_m) <= .001:
            self._remaining.pop(0)
        if not self._remaining:
            self.remaining_m = 0.0
            return self._end('completed', 'eligible_localization_at_terminal_waypoint')
        points = (pos, *(point.position_m for point in self._remaining))
        self.remaining_m = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
        goal = self._remaining[0].position_m
        fraction = min(1., allowance / math.dist(pos, goal))
        self.target = tuple(a + (b - a) * fraction for a, b in zip(pos, goal))
        self.state = 'executing'
        return self.target
