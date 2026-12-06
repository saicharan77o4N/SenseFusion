"""Selectable synthetic return fixture with explicit instrument and survey inputs."""
from dataclasses import asdict
from types import SimpleNamespace

import numpy as np

from src.navigation.adaptive_navigation import NavigationDecision, NavigationMode, NavigationState
from src.navigation.route_validator import LidarEvidence, LocalizedSensorPose, SpatialCoverage
from src.navigation.virtual_return import VirtualReturn
from src.rescue.mission_navigation import MissionNavigation
from src.sensor_health import Eligibility, HealthState
from .mission_runtime import MissionDefinition, MissionMode, MissionSample
from .navigation_source import RecordedNavigationRuntime


NS = 1_000_000_000
FRAME = 'return_validation_local'
ORIGIN = 'lidar_origin'


class ReturnValidationSource:
    """A position instrument, wall return, and separate corridor survey are fixtures."""
    controllable_sensors = ('lidar',)

    def __init__(self, mission):
        self.mission = mission
        self.controller = MissionNavigation(mission, mission_start_confirmed=True)
        self.execution = VirtualReturn(speed_m_s=1)
        self.pending_return_control = None
        self._now = 0
        self._position = (6., 0., 0.)
        self._disabled = frozenset()
        self._sample = None
        self._route = ()
        self._outbound = []
        self._travelled = []
        self._duration = 6 * NS

    @property
    def duration_ns(self):
        return self._duration

    def next_decision_timestamp_ns(self):
        return self._now if (self._now <= 16 * NS and self.execution.state not in
                             ('completed', 'rejected', 'suspended', 'cancelled')) else None

    def set_operator_overrides(self, disabled):
        self._disabled = disabled

    def scheduled_failures(self, relative_ns):
        return {}

    def _observe(self, now):
        # The simulated position instrument measures the plant after the previous
        # step. Clearance observations are separate inputs to the validator.
        rotation = ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))
        state = NavigationState(now, self._position, FRAME, now, rotation, FRAME, now,
            None, 0, .05, .01, now > 0, 'measurement_derived', 'measurement_derived', ORIGIN)
        eligible = 'lidar' not in self._disabled
        self._decision = NavigationDecision(state, NavigationMode.LIDAR_ONLY if eligible else NavigationMode.PARTIAL,
            ('lidar',) if eligible else (), (('lidar', 1. if eligible else 0.),), None, False, (),
            ('controlled_position_instrument_fixture',))
        health_state = HealthState.HEALTHY if eligible else HealthState.UNAVAILABLE
        reliability = SimpleNamespace(eligibility=Eligibility.ELIGIBLE if eligible else Eligibility.INELIGIBLE,
            effective_score=1. if eligible else 0., recovery_state='normal' if eligible else 'unavailable',
            recovery_factor=1. if eligible else 0.)
        row = SimpleNamespace(modality='lidar', sensor_id='validation_lidar', decision_timestamp_ns=now,
            measurement_timestamp_ns=now if eligible else None, age_ns=0 if eligible else None,
            reliability=reliability, reasons=(), **{name: health_state for name in
                ('availability', 'freshness', 'validity', 'signal_quality', 'temporal_stability')})
        health = SimpleNamespace(timestamp_ns=now, sensors=(row,))
        self._evidence = {'lidar_observations': (), 'coverage': ()}
        if eligible:
            scan = SimpleNamespace(timestamp_ns=now, sensor_id=row.sensor_id, coordinate_frame='os1_lidar',
                                   xyz=np.array([[12. - self._position[0], 0., 0.]]), point_count=1)
            transform = np.eye(4)
            transform[:3, 3] = self._position
            pose = LocalizedSensorPose(now, FRAME, 0, ORIGIN, transform, .05, .01, True, 'fixture position sensor')
            lidar = LidarEvidence(f'wall:{now}', scan, health, pose)
            self._evidence = {'lidar_observations': (lidar,), 'coverage': tuple(
                SpatialCoverage(f'survey:{kind}:{now}', kind, now, FRAME, ORIGIN, 0, (3., 0., 0.),
                    5., .05, lidar.evidence_id if kind == 'obstacle' else f'hazard_survey:{now}',
                    'independent controlled survey fixture', True, True) for kind in ('obstacle', 'hazard'))}
        payload = {**vars(row), 'reliability': vars(reliability), 'metrics': {}, 'provenance': {}}
        return {'sensors': (payload,)}, eligible

    def _assess(self):
        scans = self._evidence['lidar_observations']
        return self.controller.assess(self.mission, self._decision, primary_lidar=scans[0] if scans else None,
                                      coverage=self._evidence['coverage'])

    def advance(self):
        now = self.next_decision_timestamp_ns()
        if now is None:
            return None
        self._now += NS // 2
        control, self.pending_return_control = self.pending_return_control, None
        if now <= 6 * NS:
            self._position = (6. - now / NS, 0., 0.)
        health, active = self._observe(now)
        request = self.execution.state == 'idle' and now >= 6 * NS
        status = self.controller.advance(self.mission, self._decision,
            manual_return=request and control != 'cancel', cancel_return=control == 'cancel')
        if control == 'cancel':
            self.execution.cancel()
        elif request:
            report = self._assess()
            route = self.controller._planner.plan(self._decision, trigger=status['return_trigger'])
            if self.execution.start(self.mission, route, self._decision, report, **self._evidence) is not None:
                self._route = tuple(point.position_m for point in route.waypoints)
        elif now > 6 * NS:
            target = self.execution.advance(self._decision, **self._evidence)
            if target is not None:
                self._position = target
        remaining_seconds = self.execution.remaining_seconds
        if now >= 6 * NS:
            self._duration = now + (round(remaining_seconds * NS) if remaining_seconds is not None else 0)
        nav = self._decision
        positions = self._outbound if now <= 6 * NS else self._travelled
        if now == 6 * NS:
            self._travelled.append(nav.state.position_m)
        if (now <= 6 * NS or self._route) and (not positions or positions[-1] != nav.state.position_m):
            positions.append(nav.state.position_m)
        data = {**status, 'relative_timestamp_ns': now, 'health': health,
            'scan': {'timestamp_ns': now} if active else None,
            'navigation': dict(state=asdict(nav.state), mode=nav.mode.value, active_sources=nav.active_sources,
                               reliability=dict(nav.reliability), reasons=nav.reasons, provenance=nav.provenance),
            'return_execution': dict(state=self.execution.state, reason=self.execution.reason,
                                     remaining_m=self.execution.remaining_m, remaining_seconds=remaining_seconds, path=self._route,
                                     outbound=tuple(self._outbound), travelled=tuple(self._travelled))}
        self._sample = MissionSample(self.mission, now, data)
        return self._sample

    def assess(self, sample):
        if sample is None or sample is not self._sample or self.pending_return_control is not None:
            raise ValueError('Assessment requires a current, published decision')
        return MissionSample(self.mission, sample.timestamp_ns, self._assess())

    def close(self):
        self._sample = None


def create_return_validation_runtime():
    return RecordedNavigationRuntime(MissionDefinition('return_validation', MissionMode.SYNTHETIC),
                                     ReturnValidationSource)
