"""Integration tests for pipeline modes, caching and resource ownership."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from src.acquisition.pipeline import AcquisitionPipeline
from src.acquisition.synchronization import SynchronizationResult, _identity


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.rgb = self.root / "rgb.avi"
        self.thermal = self.root / "thermal.avi"
        self.cache = self.root / "cache"
        for path in (self.rgb, self.thermal):
            writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (32, 24))
            if not writer.isOpened():
                self.skipTest("OpenCV MJPG writer unavailable")
            try:
                for i in range(3):
                    writer.write(np.full((24, 32, 3), i * 50, dtype=np.uint8))
            finally:
                writer.release()

    def result(self, reliable=True, drift=False):
        return SynchronizationResult(-0.1, 0.9, 0.2, 10, reliable, "test", 
            {"rgb": _identity(str(self.rgb)), "thermal": _identity(str(self.thermal))},
            {"sampling_rate": 10, "analysis_duration": 180, "window_duration": 20,
             "max_offset": 5.0, "min_overlap": 3.0, "resize": [64, 48]},
            possible_drift=drift)

    def pipeline(self, **kwargs):
        return AcquisitionPipeline(self.rgb, self.thermal, cache_dir=self.cache, **kwargs)

    def test_automatic_cache_and_observations(self):
        with patch("src.acquisition.pipeline.synchronization.estimate_offset", return_value=self.result()) as estimate:
            with self.pipeline() as pipeline:
                self.assertFalse(pipeline.cache_hit)
                self.assertEqual(pipeline.synchronization_status, "estimated")
                self.assertEqual(pipeline.applied_offset, -0.1)
                self.assertIsNotNone(pipeline.read().frames["thermal"])
                cache_path = pipeline.cache_path
            with self.pipeline() as pipeline:
                self.assertTrue(pipeline.cache_hit)
                self.assertEqual(pipeline.cache_path, cache_path)
                self.assertEqual(pipeline.synchronization_result.correlation_score, 0.9)
            estimate.assert_called_once()

    def test_uncertain_and_drift_not_applied(self):
        for result in (self.result(reliable=False), self.result(drift=True)):
            with self.subTest(result=result), patch("src.acquisition.pipeline.synchronization.estimate_offset", return_value=result):
                # Different temporary cache directory per case avoids a prior result.
                with AcquisitionPipeline(self.rgb, self.thermal, cache_dir=self.root / str(result.possible_drift)) as pipeline:
                    self.assertEqual(pipeline.synchronization_status, "uncertain")
                    self.assertEqual(pipeline.applied_offset, 0)
                    self.assertIs(pipeline.synchronization_result, result)

    def test_manual_disabled_and_cleanup(self):
        with patch("src.acquisition.pipeline.synchronization.estimate_offset") as estimate:
            with self.pipeline(synchronization_mode="manual", manual_offset=0.1) as manual:
                self.assertEqual(manual.synchronization_status, "manual")
                self.assertEqual(manual.applied_offset, 0.1)
                self.assertIsNone(manual.read().frames["thermal"])
            self.assertIsNone(manual.read())
            manual.close()
            with self.pipeline(synchronization_mode="disabled") as disabled:
                self.assertEqual(disabled.synchronization_status, "disabled")
                self.assertEqual(disabled.applied_offset, 0)
                self.assertIsNotNone(disabled.read().frames["thermal"])
            estimate.assert_not_called()

    def test_initialization_failure_closes_open_sensor(self):
        with patch("src.acquisition.pipeline.VideoSensor") as sensor:
            opened = sensor.return_value
            sensor.side_effect = [opened, ValueError("bad thermal")]
            with self.assertRaises(ValueError):
                self.pipeline(synchronization_mode="disabled")
            opened.close.assert_called_once()

    def test_replay_initialization_failure_closes_sensors(self):
        with patch("src.acquisition.pipeline.VideoSensor") as sensor, patch(
                "src.acquisition.pipeline.ReplayEngine", side_effect=ValueError("bad replay")):
            with self.assertRaises(ValueError):
                self.pipeline(synchronization_mode="disabled")
            self.assertEqual(sensor.return_value.close.call_count, 2)


if __name__ == "__main__":
    unittest.main()
