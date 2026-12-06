import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import numpy as np

from dashboard.service import DashboardService
from src.runtime.ignite_navigation import IgniteEnvironment, IgniteSensors
from src.runtime.ignite_source import ENVIRONMENT, SENSORS, create_ignite_runtime
from src.runtime.ignite_perception import IgnitePerception
from src.perception.detection import Detection, DetectionResult
from src.acquisition.video_sensor import SensorFrame
from src.acquisition.radiometric_sensor import RadiometricFrame
from src.runtime import PlaybackController
from src.runtime.mission_runtime import MissionSample
from src.runtime.simulated_source import SimulatedMissionSource


class _Capture:
    def isOpened(self): return True
    def get(self, key):
        import cv2
        return 30 if key == cv2.CAP_PROP_FPS else 2250
    def set(self, *args): return True
    def grab(self): return True
    def read(self): return True, np.zeros((8, 8, 3), dtype=np.uint8)
    def release(self): pass


class _Clip:
    def __init__(self, root):
        self.rgb_path = 'rgb'
        self.thermal_video_path = 'thermal'
        self.samples = ()
    def thermal_at(self, now): return None


class IgniteScheduleTest(unittest.TestCase):
    @patch('src.runtime.ignite_source.cv2.VideoCapture', return_value=_Capture())
    @patch('src.runtime.ignite_source.IgniteClip', _Clip)
    def test_interactive_has_no_schedule_and_automated_keeps_it(self, capture):
        for automated in (False, True):
            options = {'automated': True} if automated else {}
            runtime = create_ignite_runtime(dataset_root='unused', perception_factory=_perception, **options)
            runtime.start(paused=True)
            try:
                self.assertEqual(runtime.scheduled_sensor_failures(28_000_000_000),
                    {'rgb': 'unavailable', 'thermal': 'unavailable', 'gps': 'unavailable'} if automated else {})
            finally:
                runtime.stop()

    def test_scheduled_windows_are_half_open_and_overlap(self):
        sensors = IgniteSensors(IgniteEnvironment(ENVIRONMENT), SENSORS)
        sec = 1_000_000_000
        for at, expected in ((0, set()), (15, {'rgb'}), (27, {'rgb', 'gps'}),
                             (28, {'rgb', 'thermal', 'gps'}), (30, {'thermal', 'gps'}),
                             (36, {'gps'}), (40, {'gps', 'lidar'}), (48, {'gps'}),
                             (60, set()), (75, {'rgb', 'thermal', 'gps'})):
            with self.subTest(second=at):
                self.assertEqual(set(sensors.scheduled_failures(at * sec)), expected)

    @patch('src.runtime.ignite_source.cv2.VideoCapture', return_value=_Capture())
    @patch('src.runtime.ignite_source.IgniteClip', _Clip)
    def test_runtime_publishes_recorded_frame_and_exact_assessment(self, capture):
        runtime = PlaybackController(create_ignite_runtime(dataset_root='unused', perception_factory=_perception))
        try:
            runtime.start(paused=True)
            runtime.step()
            status = runtime.status()['runtime']
            self.assertEqual(status['last_timestamp_ns'], 0)
            self.assertEqual(status['current']['mission_provenance'], 'ignite_recorded_video_footage_aligned_simulated_navigation')
            self.assertEqual(status['current']['sensor_deliveries']['thermal']['status'], 'unavailable')
            self.assertEqual(runtime.published_video()[2][0][0], 'rgb')
            report = runtime.assess(force=True)
            self.assertEqual(report['timestamp_ns'], 0)
            self.assertIsNone(report['data']['preferred_candidate'])
        finally:
            runtime.stop()

    @patch('src.runtime.ignite_source.cv2.VideoCapture', return_value=_Capture())
    @patch('src.runtime.ignite_source.IgniteClip', _Clip)
    def test_footage_is_unavailable_at_75_seconds(self, capture):
        runtime = create_ignite_runtime(dataset_root='unused', perception_factory=_perception)
        runtime.start(paused=True)
        source = runtime._source
        rows = {name: {'status': 'unavailable' if name == 'gps' else 'current'} for name in ('gps', 'lidar', 'imu')}
        sample = MissionSample(source.mission, 75_000_000_000, {'sensor_deliveries': rows})
        try:
            with (patch.object(SimulatedMissionSource, 'advance', return_value=sample),
                  patch.object(source, '_record_outbound'),
                  patch.object(source, '_tick', NS(navigation=NS(decision=NS(state=None)))),
                  patch.object(source, '_update_return', return_value={'state': 'rejected'})):
                deliveries = tuple(NS(modality=name, status='current') for name in ('lidar', 'rgb', 'thermal'))
                source.process(NS(timestamp_ns=sample.timestamp_ns, updates=deliveries, latest=deliveries))
                result = source.advance()
            self.assertEqual(result.data['sensor_deliveries']['rgb']['status'], 'unavailable')
            self.assertEqual(result.data['sensor_deliveries']['thermal']['status'], 'unavailable')
            self.assertEqual(source.video_frames(result), ())
        finally:
            runtime.stop()

    @patch('src.runtime.ignite_source.cv2.VideoCapture', return_value=_Capture())
    @patch('src.runtime.ignite_source.IgniteClip', _Clip)
    def test_seek_replays_state_and_preserves_transport(self, capture):
        service = DashboardService(lambda key, **options: PlaybackController(create_ignite_runtime(
            dataset_root='unused', perception_factory=_perception, automated=options.get('ignite_mode') == 'automated')))
        try:
            started = service.execute({'action': 'start', 'mission': 'ignite', 'paused': True,
                                       'ignite_mode': 'automated'})['playback']['runtime']
            clock = started['mission']['clock_id']
            seek = lambda seconds, clock_id: service.execute({'action': 'seek', 'target_ns': str(seconds * 1_000_000_000),
                                                               'clock_id': clock_id})['playback']['runtime']
            reached = seek(16, clock)
            self.assertEqual((reached['elapsed_ns'], reached['state'], reached['processed_ticks']), ('16000000000', 'paused', 161))
            tick = service.player.project_published(lambda row: row)
            self.assertEqual(tick['sensor_deliveries']['rgb']['status'], 'unavailable')
            service.execute({'action': 'resume'})
            rewound = seek(2, clock)
            self.assertEqual((rewound['elapsed_ns'], rewound['state'], rewound['processed_ticks']), ('2000000000', 'running', 21))
            self.assertNotEqual(rewound['mission']['clock_id'], clock)
            tick = service.player.project_published(lambda row: row)
            self.assertEqual(tick['sensor_deliveries']['rgb']['source_timestamp_ns'], 2_000_000_000)
            report = service.execute({'action': 'assess', 'force': True})
            self.assertEqual(report['assessment']['timestamp_ns'], '2000000000')
            self.assertEqual(report['playback']['runtime']['processed_ticks'], 21)
            with self.assertRaisesRegex(RuntimeError, 'clock changed'):
                seek(3, clock)
            identity = rewound['mission']
            service.execute(dict(action='sensor_override', operation='disable', sensors=['rgb'], command_id='test-disable',
                                 expected_revision=0, mission_id=identity['mission_id'], clock_id=identity['clock_id']))
            with self.assertRaisesRegex(RuntimeError, 'Restart to seek'):
                seek(3, identity['clock_id'])
        finally:
            service.close()

    def test_configured_trajectory_and_return_length(self):
        environment = IgniteEnvironment(ENVIRONMENT)
        points = np.array([environment.interpolate(t)[0] for t in np.linspace(0, 75, 751)])
        self.assertTrue(np.all(np.diff(points[:, :2], axis=0) >= 0))
        self.assertTrue(np.allclose(points[-1], (28, 42, 2)))
        self.assertGreater(environment.length, 50)
        self.assertTrue(np.allclose(environment.reference_state(environment.reference_duration_ns)[0], (0, 0, 2)))

    def test_reference_u_turn_regains_start_with_bounded_heading_and_acceleration(self):
        env = IgniteEnvironment(ENVIRONMENT)
        boundary = 75_000_000_000
        outbound_end = env.advance_to(boundary).drone
        env.reference_return = True
        return_start = env.advance_to(boundary).drone
        self.assertEqual(return_start.position_m, outbound_end.position_m)
        np.testing.assert_allclose(return_start.rotation_world_from_body, outbound_end.rotation_world_from_body)
        estimates = [env.advance_to(ns).drone for ns in range(boundary, env.reference_duration_ns + 1, 50_000_000)]
        positions = np.array([point.position_m for point in estimates])
        self.assertEqual(estimates[-1].position_m, (0., 0., 2.))
        self.assertEqual(estimates[-1].velocity_world_m_s, (0., 0., 0.))
        self.assertTrue(all(env.bounds.contains(point) for point in positions.tolist()))
        self.assertFalse(any(np.any(np.all((positions >= obstacle.box.minimum_m) & (positions <= obstacle.box.maximum_m), axis=1))
                             for obstacle, _, _ in env._obstacles))
        self.assertGreater(positions[:, 1].max(), outbound_end.position_m[1] + 1.)
        delta = positions[:, None, :] - env.outbound_samples[None, :, :]
        self.assertGreater(np.linalg.norm(delta, axis=2).min(axis=1).max(), 2.)
        self.assertLessEqual(max(np.linalg.norm(point.velocity_world_m_s) for point in estimates), env.reference_speed + 1e-9)
        self.assertLess(max(np.linalg.norm(point.acceleration_world_m_s2) for point in estimates), 3.)
        self.assertLess(max(abs(point.angular_velocity_body_rad_s[2]) for point in estimates), 2.)
        heading = np.unwrap([np.arctan2(point.rotation_world_from_body[1][0], point.rotation_world_from_body[0][0])
                             for point in estimates])
        self.assertGreater(abs(heading[-1] - heading[0]), 2.5)
        self.assertLess(np.max(np.abs(np.diff(heading))), .1)
        self.assertGreaterEqual((env.reference_duration_ns - boundary) / 1e9, env.return_seconds)
        self.assertLess((env.reference_duration_ns - boundary) / 1e9 - env.return_seconds, .1)


def _perception():
    class Detector:
        def infer(self, frame):
            return DetectionResult('success')
    return IgnitePerception(Detector(), Detector())


class IgniteEvidenceTest(unittest.TestCase):
    def test_fire_coverage_expects_rgb_without_unconfigured_audio(self):
        self.assertEqual(IgnitePerception(None, None).fusion.config['expected_modalities']['fire'], ['rgb'])
        from src.fusion.engine import FusionEngine
        self.assertEqual(FusionEngine().config['expected_modalities']['fire'], ['rgb', 'audio'])

    def test_distinct_tiff_fusion_recovery_and_overlap(self):
        class RGB:
            def infer(self, frame):
                return DetectionResult('success', (Detection(
                    0, 'person', .9, (0, 0, 8, 8), frame.sensor_id, frame.timestamp_seconds, {}),))

        pipe = IgnitePerception(RGB(), RGB())
        texture = np.random.default_rng(43).integers(20, 230, (32, 32, 3), dtype=np.uint8)
        thermal_pixels = np.full((32, 32), 25., dtype=np.float32)
        thermal_pixels[8:18, 8:18] = 100.

        def tick(now, stamp=None, *, rgb=False):
            frames = {}
            raw = None
            if rgb:
                frames['rgb'] = SensorFrame('ignite_rgb', round(now*10), now, texture.copy())
                frames['rgb'].provenance = {}
            if stamp is not None:
                frames['thermal'] = SensorFrame('ignite_thermal', int(stamp), stamp, texture)
                frames['thermal'].provenance = {}
                raw = RadiometricFrame('ignite_thermal', 'fixture.tiff', thermal_pixels, 'source', 'fixture')
            return pipe.process(now, frames, raw).fused

        def support(output, task):
            return next(item.support for item in output.fusion.assessments if item.task == task)

        self.assertGreater(support(tick(0., rgb=True), 'person'), 0)
        self.assertEqual(tick(.1, .1).perception.components['thermal'].status, 'success')
        held = tick(.8, .1)
        self.assertEqual(held.perception.components['thermal'].status, 'repeated')
        self.assertIsNone(support(held, 'thermal_hazard'))
        self.assertGreater(support(tick(1.102, 1.102), 'thermal_hazard'), 0)
        outage = tick(1.2)
        self.assertIsNone(support(outage, 'thermal_hazard'))
        self.assertIsNone(support(outage, 'person'))
        self.assertIsNone(support(tick(2.105, 2.105), 'thermal_hazard'))
        self.assertGreater(support(tick(3.107, 3.107), 'thermal_hazard'), 0)


if __name__ == '__main__':
    unittest.main()
