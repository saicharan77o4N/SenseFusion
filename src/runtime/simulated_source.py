"""Cooperative runtime source for the integrated geometric simulator.

The sampler owns truth; only its due-time deliveries reach the integration.
No synthetic truth map, future state, raw cloud, or clearance is exported.
"""
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from src.rescue import MissionIdentity, SpatialReference
from src.simulation import FacilityEnvironment, SimulatedSensors
from src.simulation.navigation import DENSE_LIDAR_BEAMS, DENSE_ODOMETRY, SimulatedNavigation
from src.simulation.rescue_integration import SimulatedRescueIntegration
from src.simulation.perception import ProxyResult
from src.simulation.sensors import MODALITIES
from .mission_runtime import MissionDefinition, MissionMode, MissionSample, validate_report_identity
from .navigation_source import RecordedNavigationRuntime, _check_return_timestamps, _display_ray_space, _display_scan

ROOT = Path(__file__).resolve().parents[2]


def _perception_payload(result):
    if result is None:
        return None
    p = result.fused.perception
    components = {}
    for name, c in p.components.items():
        evidence = c.evidence
        details = (asdict(evidence) if isinstance(evidence, ProxyResult) else
                   {k: asdict(v) for k, v in evidence.items()} if isinstance(evidence, dict) else None)
        components[name] = dict(status=c.status, source_timestamp_seconds=c.source_timestamp_seconds,
                                age_seconds=c.age_seconds, measurement_id=c.measurement_id,
                                content_revision=c.content_revision, evidence=details)
    return dict(decision_timestamp_seconds=p.timestamp_seconds, perception=components,
                health=asdict(p.health), reliability=asdict(p.reliability), recovery=asdict(p.recovery),
                fusion=asdict(result.fused.fusion), missing=asdict(result.missing),
                perception_limitations=p.limitations)


class SimulatedMissionSource:
    """One sampler/integration per run, emitting one sample per LiDAR decision.

    Consume all intervening due times. Controls apply at the next LiDAR decision,
    not an intermediate IMU poll. No lookahead past the emitted decision.
    """
    controllable_sensors = MODALITIES

    def __init__(self, mission, sampler, integration, *, display_cell_limit=512, max_polls_per_tick=4096,
                 display_scan_limit=0):
        if not isinstance(mission, MissionIdentity) or not mission.synthetic or integration.mission != mission:
            raise ValueError('Expected matching synthetic mission identity')
        for v in (display_cell_limit, max_polls_per_tick):
            if type(v) is not int or v <= 0:
                raise ValueError('Expected positive display and poll limits')
        self.mission = mission
        self._sampler, self._integration = sampler, integration
        self._display_cell_limit, self._max_polls = display_cell_limit, max_polls_per_tick
        self._display_scan_limit = display_scan_limit
        self._current = self._tick = None
        self._last_poll = -1
        self._polls = 0
        self.pending_return_control = None

    def set_operator_overrides(self, disabled):
        self._sampler.set_operator_overrides(disabled)

    def scheduled_failures(self, relative_ns):
        return self._sampler.scheduled_failures(relative_ns)

    def next_decision_timestamp_ns(self):
        """Every scheduled LiDAR delivery, including outages, emits a decision."""
        schedule = getattr(self._sampler, 'next_lidar_sample_ns', None)
        return schedule() if schedule is not None else None

    @property
    def duration_ns(self):
        return getattr(self._sampler, 'duration_ns', None)

    def advance(self):
        self._current = self._tick = None
        if self._sampler is None:
            return None
        for _ in range(self._max_polls):
            now = self._sampler.next_sample_ns()
            if now is None:
                return None
            if type(now) is not int or now <= self._last_poll:
                raise ValueError('Simulation poll clock must advance')
            poll = self._sampler.poll(now)
            if poll.timestamp_ns != now:
                raise ValueError('Simulation sampler clock mismatch')
            lidar_due = any(d.modality == 'lidar' for d in poll.updates)
            tick = self._integration.process(poll,
                manual_return=lidar_due and self.pending_return_control == 'request',
                cancel_return=lidar_due and self.pending_return_control == 'cancel')
            self._last_poll, self._polls = now, self._polls + 1
            if tick is None:
                if lidar_due:
                    raise ValueError('LiDAR decision unexpectedly missing')
                continue
            if not lidar_due or tick.mission != self.mission or tick.timestamp_ns != now:
                raise ValueError('Simulation integration clock mismatch')
            validate_report_identity(tick.status, mission=self.mission, timestamp_ns=now)
            nav = tick.navigation
            decision = nav.decision
            if decision.state.timestamp_ns != now or nav.item.health.timestamp_ns != now:
                raise ValueError('Simulation navigation clock mismatch')
            ref = SpatialReference.from_navigation(self.mission, decision)
            scan = nav.item.observation.lidar
            deliveries = {}
            for d in poll.latest:
                m = d.measurement
                deliveries[d.modality] = dict(sensor_id=d.sensor_id, status=d.status,
                    is_new=d.is_new, restored=d.restored, source_timestamp_ns=None if m is None else m.timestamp_ns,
                    measurement_id=None if m is None else m.measurement_id,
                    content_revision=None if m is None else m.content_revision)
            payload = {**tick.status, 'relative_timestamp_ns': now,
                'mission_provenance': 'synthetic_sensor_proxies_not_neural_inference',
                'duration_ns': self._sampler.duration_ns, 'processed_sensor_polls': self._polls,
                'sensor_deliveries': deliveries, 'health': asdict(nav.item.health),
                'navigation': dict(state=asdict(decision.state), mode=decision.mode.value,
                    active_sources=decision.active_sources, reliability=dict(decision.reliability),
                    reasons=decision.reasons, provenance=decision.provenance),
                'spatial_reference': None if ref is None else asdict(ref),
                'scan': None if scan is None else dict(scan_id=scan.scan_id, timestamp_ns=scan.timestamp_ns,
                    coordinate_frame=scan.coordinate_frame, point_count=scan.point_count),
                'observations': [] if tick.perception is None else [self._serialize_perception(tick)],
                'rescue_events': [e.to_dict() for e in tick.events],
                'incident_summary': dict(events_by_information_kind=dict(Counter(e.information_kind.value for e in tick.events)))}
            self.pending_return_control = None
            self._tick = tick
            self._current = MissionSample(self.mission, now, payload)
            return self._current
        raise ValueError('Simulation polls per decision exceed configured budget')

    def _serialize_perception(self, tick):
        return _perception_payload(tick.perception)

    def assess(self, sample):
        if sample is None or sample is not self._current or self.pending_return_control is not None:
            raise ValueError('Assessment requires exact current simulation sample and no pending return control')
        now = sample.timestamp_ns
        report = self._integration.assess(self._tick)
        for part in (report, report['rescue_snapshot'], report['priority']):
            validate_report_identity(part, mission=self.mission, timestamp_ns=now)
        _check_return_timestamps(report, now)
        ref = SpatialReference.from_navigation(self.mission, self._tick.navigation.decision)
        if report['spatial_reference'] != (None if ref is None else asdict(ref)):
            raise ValueError('Simulation assessment spatial reference mismatch')
        rays = report['ray_space']
        if rays is not None:
            if rays['timestamp_ns'] != now or (rays['available'] and (ref is None or
                    (rays['coordinate_frame'], rays['position_origin'], rays['segment']) !=
                    (ref.coordinate_frame, ref.position_origin, ref.segment))):
                raise ValueError('Simulation ray-space timestamp or reference mismatch')
        # No coverage is supplied by this source. Never publish provisional clearance.
        if report['preferred_candidate'] is not None or any(
            impact is not None and impact['status'] == 'provisionally_clear'
            for impact in (report['original_impact'], report['alternative_impact'])):
            raise ValueError('Unexpected clearance without independent simulated coverage')
        payload = {**report, 'mission_provenance': 'synthetic_sensor_proxies_not_neural_inference',
                   'ray_space': _display_ray_space(rays, self.mission, self._display_cell_limit)}
        if self._display_scan_limit:
            nav = self._tick.navigation
            payload['display_scan'] = _display_scan(nav.item, nav.decision, self._display_scan_limit)
        return MissionSample(self.mission, now, payload)

    def close(self):
        # Sampler and integration own only in-memory state.
        self._current = self._tick = self._sampler = self._integration = None
        self.pending_return_control = None


def create_simulated_runtime(environment_config_path=ROOT/'config/simulation/industrial_fire_37a.json', *,
                             sensor_config_path=ROOT/'config/simulation/sensors_37b.json',
                             display_cell_limit=512, max_polls_per_tick=4096, navigation_profile='baseline',
                             display_scan_limit=0,
                             **runtime_options):
    """Fresh deterministic simulation per runtime start, fresh run clock each time."""
    env_path, sensor_path = Path(environment_config_path).resolve(), Path(sensor_config_path).resolve()
    definition = MissionDefinition(FacilityEnvironment(env_path).mission_id, MissionMode.SYNTHETIC)
    if navigation_profile not in ('baseline', 'dense_plane'):
        raise ValueError('Unknown simulation navigation profile')
    if type(display_scan_limit) is not int or not 0 <= display_scan_limit <= 2048:
        raise ValueError('Invalid display scan limit')
    for v in (display_cell_limit, max_polls_per_tick):
        if type(v) is not int or v <= 0:
            raise ValueError('Expected positive display and poll limits')

    def factory(mission):
        env = FacilityEnvironment(env_path)
        if env.mission_id != mission.mission_id:
            raise ValueError('Simulation configuration changed mission identity')
        dense = navigation_profile == 'dense_plane'
        sampler = SimulatedSensors(env, sensor_path, lidar_beams=DENSE_LIDAR_BEAMS if dense else None)
        navigation = SimulatedNavigation(odometry_overrides=DENSE_ODOMETRY) if dense else None
        return SimulatedMissionSource(mission, sampler, SimulatedRescueIntegration(mission, navigation=navigation),
            display_cell_limit=display_cell_limit, max_polls_per_tick=max_polls_per_tick,
            display_scan_limit=display_scan_limit)

    # Reuse the existing queued return-control runtime; it is mode-independent.
    return RecordedNavigationRuntime(definition, factory, **runtime_options)
