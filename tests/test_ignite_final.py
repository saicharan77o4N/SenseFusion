import unittest
import cv2
import numpy as np
from dataclasses import asdict
from types import SimpleNamespace

from dashboard.overlays import group_hotspots
from dashboard.cameras import CameraCache
from dashboard.service import DashboardService
from src.perception.detection import Detection, DetectionResult
from src.runtime.ignite_perception import IgnitePersonDetector
from src.runtime.ignite_perception import screen_ignite_detections
from src.acquisition.video_sensor import SensorFrame
from src.rescue import MissionIdentity


class IgniteFinalTest(unittest.TestCase):
    def test_native_overlay_captures_between_jpegs_and_clears_after_rgb_loss(self):
        cache = CameraCache(clock=lambda: 0)
        mission = MissionIdentity('ignite', 'overlay-clock', True)
        pixels = np.zeros((100, 100, 3), dtype=np.uint8)

        def publish(index, x=None, revision='', clock=mission):
            stamp = index * 100_000_000
            frame = SensorFrame('ignite_rgb', index, stamp / 1e9, pixels, content_revision=revision)
            groups = [dict(model='fire', state='observed', boxes=[] if x is None else [
                dict(label='smoke', bounds=(x, 10, x + 20, 30), confidence=.81)])]
            return cache.project(clock, stamp, [('rgb', frame, stamp)], encode=True,
                                 overlays=lambda *_: groups)

        first = publish(50)
        matched = publish(51, 10)
        self.assertEqual(first['feeds']['rgb']['frame']['token'], matched['feeds']['rgb']['frame']['token'])
        self.assertEqual(matched['ignite_rgb_overlays']['samples'][0]['source_timestamp_ns'], 5_100_000_000)
        next_box = publish(56, 14)['ignite_rgb_overlays']['samples'][-1]['boxes'][0]
        self.assertEqual(next_box['bounds'], (13, 10, 33, 30))
        self.assertEqual(next_box['confidence'], .81)
        self.assertNotIn('ignite_rgb_overlays', publish(57, revision='changed'))
        publish(58, 25)
        lost = cache.project(mission, 5_900_000_000, [], encode=True)
        self.assertNotIn('ignite_rgb_overlays', lost)
        self.assertNotIn('ignite_rgb_overlays', publish(60))
        publish(61, 25)
        self.assertNotIn('ignite_rgb_overlays', publish(62, clock=MissionIdentity('ignite', 'new', True)))

    def test_ignite_crop_preserves_source_box_identity_without_processing_aircraft_edges(self):
        class Detector:
            def infer(self, frame):
                self.input_shape = frame.frame.shape
                return DetectionResult('success', (Detection(0, 'person', .18, (4, 5, 13, 26),
                                                               frame.sensor_id, frame.timestamp_seconds, {}),))
        detector = Detector()
        frame = SensorFrame('ignite_rgb', 2100, 70., np.zeros((1080, 1920, 3), dtype=np.uint8))
        result = screen_ignite_detections(IgnitePersonDetector(detector).infer(frame))
        self.assertEqual(detector.input_shape, (875, 1420, 3))
        self.assertEqual(result.detections[0].bbox_xyxy, (244, 120, 253, 141))
        self.assertEqual(result.detections[0].timestamp_seconds, 70.)
    def test_observation_timeline_excludes_localized_and_cached_rows_and_resets_clock(self):
        service = DashboardService()
        service.selected = 'ignite'
        evidence = dict(evidence_id='rgb:source', source_timestamp_ns=10, modality='rgb',
                        polarity='positive', sensor_id='ignite_rgb', detector='fire', model_score=.8)
        observation = dict(information_kind='observed', kind='smoke', location=None, evidence=[evidence])
        current = {'rescue_events': [observation,
                    {**observation, 'location': {'position_m': [1, 2, 3]},
                     'evidence': [{**evidence, 'evidence_id': 'localized'}]},
                    {**observation, 'evidence': [{**evidence, 'evidence_id': 'cached', 'cached': True}]}]}
        for now in (10, 20):
            events = service._project_tick(current, now, {'clock_id': 'first'})['observation_events']
            self.assertEqual([row['id'] for row in events], ['rgb:source'])
            self.assertNotIn('location', events[0])
        self.assertEqual(service._project_tick({}, 0, {'clock_id': 'restart'})['observation_events'], [])

    def test_ending_frames_have_a_separate_historical_lease(self):
        service = DashboardService()
        service.selected = 'ignite'
        mission = MissionIdentity('ignite_hybrid_0001', 'fixture-clock', True)
        pixels = np.zeros((8, 8, 3), dtype=np.uint8)
        previous = 74_900_000_000
        frame = SensorFrame('ignite_rgb', 2247, previous / 1e9, pixels)
        service.player = SimpleNamespace(published_video=lambda: (mission, previous, (('rgb', frame, previous),)))

        def status(state, elapsed):
            return {'playback': {'runtime': {'state': state, 'mission': asdict(mission), 'elapsed_ns': str(elapsed)}}}

        self.assertNotIn('cameras', service._with_cameras(status('running', previous), False))
        ended = service._with_cameras(status('running', 75_000_000_000), True)['cameras']
        self.assertTrue(ended['historical'])
        self.assertIsNone(ended['feeds']['thermal']['frame'])
        token = ended['feeds']['rgb']['frame']['token']
        self.assertEqual(ended['feeds']['rgb']['frame']['aligned_timestamp_ns'], str(previous))
        self.assertEqual(service._with_cameras(status('completed', 75_000_000_000), True)['cameras'], ended)
        self.assertTrue(service.camera_image('rgb', token))
        service.player.published_video = lambda: (None, None, ())
        service._with_cameras(status('stopped', 75_000_000_000), False)
        self.assertIsNone(service.camera_image('rgb', token))

    def test_raw_candidates_stay_outside_the_admitted_set(self):
        raw = tuple(Detection(i, label, score, (0, 0, 10, 10), 'rgb', 0., {})
                    for i, (label, score) in enumerate((('person', .30), ('fire', .52), ('smoke', .66), ('fire', .6))))
        result = screen_ignite_detections(DetectionResult('success', raw))
        self.assertEqual(result.raw_candidates, raw)
        self.assertEqual([item.label for item in result.detections], ['smoke', 'fire'])
        self.assertTrue(all(d.model_provenance['confirmation'] == 'unconfirmed_visual_candidate'
                            for d in result.detections))

    def test_hotspot_grouping_changes_only_display_geometry(self):
        boxes = [(0, 0, 9, 9), (14, 0, 28, 9), (42, 42, 49, 49)]
        self.assertEqual(group_hotspots(boxes), [(0, 0, 28, 9), boxes[-1]])
        self.assertEqual(len(boxes), 3)

    def test_circular_red_marker_is_withheld_at_any_box_location(self):
        for x, y in ((40, 40), (72, 66)):
            pixels = np.zeros((120, 120, 3), dtype=np.uint8)
            cv2.circle(pixels, (x, y), 16, (85, 100, 250), -1)
            marker = Detection(0, 'fire', .65, (x-17, y-17, x+17, y+17), 'rgb', 0., {})
            screened = screen_ignite_detections(DetectionResult('success', (marker,)), pixels)
            self.assertEqual(screened.raw_candidates, (marker,))
            self.assertEqual(screened.detections, ())

    def test_return_source_executes_or_cancels_via_shared_controls(self):
        for outcome in ('completed', 'cancelled', 'suspended'):
            service = DashboardService()
            self.addCleanup(service.close)
            service.execute(dict(action='start', mission='return_validation', paused=True))
            for _ in range(13):
                packet = service.execute(dict(action='step'), compact=True, visualization=True)
            self.assertEqual(packet['visualization']['return_execution']['state'], 'accepted')
            self.assertEqual(packet['visualization']['return_execution']['remaining_seconds'], 6)
            self.assertEqual(packet['playback']['runtime']['duration_ns'], '12000000000')
            if outcome == 'cancelled':
                service.execute(dict(action='cancel_return'))
            elif outcome == 'suspended':
                mission = packet['playback']['runtime']['mission']
                service.execute(dict(action='sensor_override', command_id='drop-validation-lidar',
                    mission_id=mission['mission_id'], clock_id=mission['clock_id'], expected_revision=0,
                    operation='disable', sensors=['lidar']))
            for _ in range(13):
                packet = service.execute(dict(action='step'), compact=True, visualization=True)
                if packet['visualization']['return_execution']['state'] == outcome:
                    break
            execution = packet['visualization']['return_execution']
            self.assertEqual(execution['state'], outcome)
            end = packet['playback']['runtime']['elapsed_ns']
            self.assertEqual(packet['playback']['runtime']['duration_ns'], end)
            completed = service.execute(dict(action='step'), compact=True, visualization=True)
            self.assertEqual(completed['playback']['runtime']['state'], 'completed')
            self.assertEqual(completed['playback']['runtime']['elapsed_ns'], end)
            if outcome == 'completed':
                self.assertEqual(execution['remaining_m'], 0.)
                self.assertEqual(packet['visualization']['navigation']['position'], [6., 0., 0.])
