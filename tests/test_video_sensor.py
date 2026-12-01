"""Tests for sequential video acquisition."""

import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from src.acquisition.video_sensor import VideoSensor


class VideoSensorTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.path = Path(self.temp_dir.name) / "sample.avi"
        writer = cv2.VideoWriter(str(self.path), cv2.VideoWriter_fourcc(*"MJPG"), 10.0, (32, 24))
        if not writer.isOpened():
            self.skipTest("OpenCV MJPG video writer is unavailable")
        try:
            for value in (0, 80, 160):
                writer.write(np.full((24, 32, 3), value, dtype=np.uint8))
        finally:
            writer.release()

    def test_metadata_and_frames(self):
        with VideoSensor(self.path, "rgb") as sensor:
            self.assertAlmostEqual(sensor.fps, 10.0)
            self.assertEqual(sensor.resolution, (32, 24))
            self.assertEqual(sensor.frame_count, 3)
            self.assertAlmostEqual(sensor.duration_seconds, 0.3)
            for index in range(3):
                frame = sensor.read()
                self.assertIsNotNone(frame)
                self.assertEqual(frame.sensor_id, "rgb")
                self.assertEqual(frame.frame_index, index)
                self.assertAlmostEqual(frame.timestamp_seconds, index / 10.0)
                self.assertEqual(frame.frame.shape, (24, 32, 3))
            self.assertIsNone(sensor.read())
            self.assertIsNone(sensor.read())
        self.assertIsNone(sensor.read())
        sensor.close()

    def test_missing_path(self):
        with self.assertRaises(FileNotFoundError):
            VideoSensor(self.path.parent / "missing.avi", "missing")

    def test_unreadable_file(self):
        path = self.path.parent / "invalid.avi"
        path.write_bytes(b"not a video")
        with self.assertRaises(ValueError):
            VideoSensor(path, "invalid")


if __name__ == "__main__":
    unittest.main()
