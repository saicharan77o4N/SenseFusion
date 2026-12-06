"""Replay recorded IGNITE perception with independent simulated navigation."""

import os
from copy import copy
from dataclasses import asdict
from pathlib import Path

import cv2
import numpy as np

from src.acquisition.ignite import IgniteClip, DURATION_NS, NS
from src.acquisition.video_sensor import SensorFrame
from src.perception.fire_detector import FireDetector
from src.navigation.virtual_return import VirtualReturn
from src.simulation.navigation import DENSE_LIDAR_BEAMS, DENSE_ODOMETRY, SimulatedNavigation
from src.simulation.rescue_integration import SimulatedRescueIntegration, current_lidar
from src.startup import report_startup
from .fire_source import _observation_payload
from .ignite_perception import IgniteFireDetector, IgnitePerception, IgnitePersonDetector, thermal_frame, LIMITATIONS
from .ignite_navigation import IgniteEnvironment, IgniteSensors
from .ignite_cache import CachedDetector, load_cache
from .mission_runtime import MissionDefinition, MissionMode, MissionSample
from .navigation_source import RecordedNavigationRuntime
from .simulated_source import SimulatedMissionSource

ROOT = Path(__file__).resolve().parents[2]
ENVIRONMENT = ROOT / 'config/simulation/ignite_navigation_43.json'
SENSORS = ROOT / 'config/simulation/ignite_sensors_43.json'
PROVENANCE = 'ignite_recorded_video_footage_aligned_simulated_navigation'


class IgniteMissionSource(SimulatedMissionSource):
    """Apply delivery gates to real camera inputs at the shared LiDAR decision."""
    controllable_sensors = ('rgb', 'thermal', 'gps', 'lidar', 'imu')

    def __init__(self, mission, sampler, integration, root, perception, *, automated=False):
        super().__init__(mission, sampler, integration, display_scan_limit=1024)
        self.clip = IgniteClip(root)
        self._pipeline = perception
        self._rgb = cv2.VideoCapture(str(self.clip.rgb_path))
        if (not self._rgb.isOpened() or abs(self._rgb.get(cv2.CAP_PROP_FPS) - 30) > .01
                or round(self._rgb.get(cv2.CAP_PROP_FRAME_COUNT)) != 2250):
            self._rgb.release()
            raise ValueError('IGNITE RGB clip must have 2250 frames at 30 fps')
        self._thermal_index = {sample.measurement_id: i for i, sample in enumerate(self.clip.samples)}
        self._frames = ()
        self._camera_rows = {}
        self._next_frame = 0
        self._thermal_cutoff = -1
        self._held_thermal = None
        self._assessed_window = False
        self._automated = automated
        self.execution = VirtualReturn()
        self._return_path = ()
        self._outbound = []
        self._outbound_ref = None
        self._return_travelled = []
        self._return_ref = None
        self._terminal_return = False
        self._return_duration = sampler.reference_environment.reference_duration_ns
        self._reference_journey = None
        integration.perception = self

    @property
    def duration_ns(self):
        return self._return_duration

    def next_decision_timestamp_ns(self):
        return None if self._terminal_return else super().next_decision_timestamp_ns()

    def _decode(self, index):
        position = self._next_frame
        if index < position or index - position > 30:
            if not self._rgb.set(cv2.CAP_PROP_POS_FRAMES, index):
                raise ValueError('Unable to seek IGNITE recording')
            position = index
        while position < index:
            if not self._rgb.grab():
                raise ValueError('Unable to advance IGNITE recording')
            position += 1
        ok, image = self._rgb.read()
        if not ok:
            raise ValueError('Unable to decode IGNITE frame')
        self._next_frame = index + 1
        return image

    def process(self, poll):
        if not any(row.modality == 'lidar' for row in poll.updates):
            return None
        now = poll.timestamp_ns
        streams = {row.modality: row for row in poll.latest}
        frames, wire, radiometric = {}, [], None
        rows = {}
        for name in ('rgb', 'thermal'):
            enabled = now < DURATION_NS and streams[name].status == 'current'
            previous = self._camera_rows.get(name, {})
            measurement = None
            waiting_first = False
            if name == 'thermal':
                if not enabled:
                    self._thermal_cutoff = now
                    self._held_thermal = None
                else:
                    candidate = self.clip.thermal_at(now)
                    waiting_first = candidate is None
                    if candidate and candidate[0].timestamp_ns > self._thermal_cutoff and candidate[1] <= 1_500_000_000:
                        measurement = candidate[0]
            frame, stamp, identity = None, None, None
            if enabled and name == 'rgb':
                index = now * 30 // NS
                stamp = index * NS // 30
                identity = f'ignite_rgb:{index}'
                frame = SensorFrame('ignite_rgb', index, stamp / NS, self._decode(index))
                frame.provenance = {'dataset': 'IGNITE 0001', 'representation': 'RGB clip'}
            elif measurement is not None:
                stamp, identity = measurement.timestamp_ns, measurement.measurement_id
                if self._held_thermal is None or self._held_thermal[0] != identity:
                    self._held_thermal = (identity, *thermal_frame(self.clip, measurement, self._thermal_index[identity]))
                _, frame, radiometric = self._held_thermal
            frames[name] = frame
            if frame is not None:
                wire.append((name, frame, stamp))
            rows[name] = dict(sensor_id='ignite_' + name, status='current' if frame is not None else 'unavailable',
                source_timestamp_ns=stamp, measurement_id=identity, content_revision='' if frame is not None else None,
                is_new=identity is not None and identity != previous.get('measurement_id'),
                restored=frame is not None and previous.get('status') == 'unavailable')
            if waiting_first:
                rows[name]['waiting_first'] = True
        self._frames, self._camera_rows = tuple(wire), rows
        return self._pipeline.process(now / NS, frames, radiometric)

    def _serialize_perception(self, tick):
        observation = _observation_payload(tick.perception, ())
        for name in ('person', 'fire'):
            result = tick.perception.fused.perception.components[name].evidence
            observation['perception'][name]['raw_candidates'] = [
                asdict(candidate) for candidate in getattr(result, 'raw_candidates', ())]
        return observation

    def advance(self):
        if self._terminal_return:
            return None
        self._frames = ()
        if self._automated and not self._assessed_window and self.next_decision_timestamp_ns() == 65 * NS:
            self._assessed_window = True
            if self.pending_return_control is None and not self._integration.controller.status()['return_requested']:
                self.pending_return_control = 'request'
        emergency = self.next_decision_timestamp_ns() == DURATION_NS
        cancel = self.pending_return_control == 'cancel'
        if emergency and not self._integration.controller.status()['return_requested']:
            self.pending_return_control = 'request'
        sample = super().advance()
        if sample is None:
            return None
        deliveries = {name: sample.data['sensor_deliveries'][name] for name in ('gps', 'lidar', 'imu')}
        if sample.timestamp_ns <= DURATION_NS:
            self._record_outbound(self._tick.navigation.decision.state)
        execution = self._update_return(sample, emergency, cancel) if sample.timestamp_ns >= DURATION_NS else None
        reference = self._reference_payload(sample.timestamp_ns)
        self._current = MissionSample(self.mission, sample.timestamp_ns, {
            **sample.data, 'sensor_deliveries': {**deliveries, **self._camera_rows},
            'mission_provenance': PROVENANCE, 'limitations': LIMITATIONS,
            'image_motion': self._sampler.motion_status(sample.timestamp_ns), 'duration_ns': self.duration_ns,
            'inference_cache_hits': {name: getattr(model, 'hits', 0) for name, model in self._pipeline.models.items()},
            'return_verdict': 'no_eligible_route' if execution and execution['state'] == 'rejected' else None,
            'reference_journey': reference,
            **({'return_execution': execution} if execution else {})})
        return self._current

    def _record_outbound(self, state):
        if state.position_m is None or state.position_timestamp_ns != state.timestamp_ns:
            return
        reference = state.position_frame, state.position_origin, state.segment
        if reference != self._outbound_ref or not state.continuity:
            self._outbound_ref, self._outbound = reference, []
        if not self._outbound or self._outbound[-1] != state.position_m:
            self._outbound.append(state.position_m)
            if len(self._outbound) > 1024:
                del self._outbound[1]

    def _update_return(self, sample, emergency, cancel):
        nav = self._tick.navigation
        decision = nav.decision
        state = decision.state
        scan = current_lidar(nav)
        # The current scan is evidence. The exploration mission has no independent survey.
        evidence = {'lidar_observations': (scan,) if scan is not None else ()}
        if emergency and not cancel:
            self._return_ref = self._outbound_ref
            assessment = self.assess(sample).data
            route = self._integration.controller._planner.plan(decision, trigger=sample.data['return_trigger'])
            if self.execution.start(self.mission, route, decision, assessment, **evidence) is not None:
                self._return_path = tuple(point.position_m for point in route.waypoints)
            else:
                impact = assessment.get('original_impact') or {}
                rejection = dict.fromkeys((*route.reasons, *((impact.get('validation') or {}).get('reasons') or ()),
                                           *assessment.get('coverage_guard_reasons', ())))
                if rejection:
                    self.execution.reason = ', '.join(rejection)
                self._reference_journey = 'playing'
                self._sampler.reference_environment.reference_return = True
        elif self._reference_journey == 'playing':
            if cancel:
                self._reference_journey = 'cancelled'
            elif sample.timestamp_ns >= self._sampler.reference_environment.reference_duration_ns:
                self._reference_journey = 'finished'
        elif cancel:
            if emergency:
                self.execution._end('cancelled', 'operator_cancelled')
            else:
                self.execution.cancel()
        elif state.orientation is None or state.orientation_frame != state.position_frame or state.orientation_timestamp_ns != state.timestamp_ns:
            self.execution._end('suspended', 'current_orientation_unavailable')
        else:
            target = self.execution.advance(decision, **evidence)
            if target is not None:
                delta = np.asarray(target) - np.asarray(state.position_m)
                self._sampler.command_body_step(np.asarray(state.orientation).T @ delta)
        if self._return_path and self._return_ref == (state.position_frame, state.position_origin, state.segment) and state.position_m is not None:
            if not self._return_travelled or self._return_travelled[-1] != state.position_m:
                self._return_travelled.append(state.position_m)
                self._return_travelled = self._return_travelled[-1024:]
        remaining_time = self.execution.remaining_seconds
        active = remaining_time is not None
        self._terminal_return = not active and self._reference_journey != 'playing'
        if self._reference_journey != 'playing':
            self._return_duration = sample.timestamp_ns + (round(remaining_time * NS) if active else 0)
        return dict(state=self.execution.state, reason=self.execution.reason, remaining_m=self.execution.remaining_m,
                    remaining_seconds=remaining_time, path=self._return_path, outbound=tuple(self._outbound),
                    travelled=tuple(self._return_travelled), reference=self._return_ref)

    def _reference_payload(self, now):
        environment = self._sampler.reference_environment
        position, remaining = (environment.reference_state(now) if self._reference_journey else
                               (tuple(float(v) for v in environment.interpolate(min(now, DURATION_NS) / NS)[0]), None))
        route = environment.return_samples[::10]
        traveled = () if remaining is None else (*route[environment.distances[::10] <= environment.length - remaining].tolist(), position)
        return dict(state=self._reference_journey or 'exploration', position=position,
                    heading=None if remaining is None else environment.reference_heading(now), remaining_m=remaining,
                    remaining_seconds=None if remaining is None else max(0., environment.return_seconds - (now - DURATION_NS) / NS),
                    length_m=environment.length, outbound=environment.outbound_samples[::10].tolist(), travelled=traveled)

    def assess(self, sample):
        result = super().assess(sample)
        return MissionSample(result.mission, result.timestamp_ns,
                             {**result.data, 'mission_provenance': PROVENANCE, 'limitations': LIMITATIONS})

    def video_frames(self, sample):
        return self._frames if sample is self._current else ()

    def close(self):
        self._rgb.release()
        self._frames = ()
        self._held_thermal = self._pipeline = None
        super().close()


def create_ignite_runtime(*, dataset_root=None, firewatch_backend='opencv_cpu', perception_factory=None, automated=False):
    root = Path(dataset_root or os.environ.get('SENSEFUSION_IGNITE_ROOT', Path.home() / 'IGNITE'))
    definition = MissionDefinition('ignite_hybrid_0001', MissionMode.SYNTHETIC)
    models = None
    cache = None
    cached_revision = None

    def factory(mission):
        nonlocal models, cache, cached_revision
        if perception_factory is None:
            if models is None:
                report_startup('Loading IGNITE person and fire/smoke detectors')
                from src.perception.rgb_detector import RGBDetector
                models = (RGBDetector(ROOT / 'config/perception.json'),
                          FireDetector(ROOT / 'config/fire_perception.json', backend=firewatch_backend))
            person, fire = (copy(model) for model in models)
            for detector in (person, fire):
                detector._last_seen, detector._last_inference = {}, {}
            rgb_path = root / 'clip_0001/rgb.mp4'
            stat = rgb_path.stat()
            revision = stat.st_size, stat.st_mtime_ns
            if cache is None or cached_revision != revision:
                cache, cached_revision = load_cache(rgb_path, firewatch_backend), revision
            wrapped = (IgnitePersonDetector(person), IgniteFireDetector(fire))
            perception = IgnitePerception(*(CachedDetector(model, cache[name]) if cache.get(name) else model
                 for name, model in zip(('person', 'fire'), wrapped)))
        else:
            perception = perception_factory()
        sampler = IgniteSensors(IgniteEnvironment(ENVIRONMENT), SENSORS, lidar_beams=DENSE_LIDAR_BEAMS,
                                   scheduled_faults=automated)
        navigation = SimulatedNavigation(odometry_overrides=DENSE_ODOMETRY)
        integration = SimulatedRescueIntegration(mission, navigation=navigation)
        return IgniteMissionSource(mission, sampler, integration, root, perception, automated=automated)

    return RecordedNavigationRuntime(definition, factory)
