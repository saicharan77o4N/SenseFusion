import unittest
from types import SimpleNamespace

from src.perception.detection import DetectionResult
from src.runtime.ignite_cache import CachedDetector


class CacheTest(unittest.TestCase):
    def test_exact_identity_and_live_fallback_respect_cadence(self):
        calls = []
        detector = SimpleNamespace(detector=SimpleNamespace(interval=.2),
            infer=lambda frame: calls.append(frame.frame_index) or DetectionResult('success'))
        rows = {'0': dict(sensor_id='ignite_rgb', timestamp=0., detections=[]),
                '6': dict(sensor_id='ignite_rgb', timestamp=.4, detections=[])}
        cache = CachedDetector(detector, rows)
        frame = lambda index, stamp: SimpleNamespace(frame_index=index, timestamp_seconds=stamp, sensor_id='ignite_rgb')
        self.assertEqual(cache.infer(frame(0, 0)).status, 'success')
        self.assertEqual(cache.infer(frame(3, .1)).status, 'skipped')
        self.assertEqual(cache.infer(frame(6, .2)).status, 'success')
        self.assertEqual(calls, [6])
        self.assertEqual(cache.hits, 1)
