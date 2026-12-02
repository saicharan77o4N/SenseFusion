import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from src.acquisition.navigation_pipeline import NavigationPipeline


class NavigationTests(unittest.TestCase):
    def test_first_interval_and_eof(self):
        lidar, imu = MagicMock(), MagicMock()
        lidar.origin_ns = 100
        lidar.calibration = [{"path": "calibration/test"}]
        lidar.provenance = {"dataset": "independent"}
        lidar.read.side_effect = [SimpleNamespace(timestamp_ns=100, relative_timestamp_ns=0),
                                  SimpleNamespace(timestamp_ns=200, relative_timestamp_ns=100),
                                  SimpleNamespace(timestamp_ns=300, relative_timestamp_ns=200), None]
        imu.read_interval.side_effect = [[], ["sample"], []]
        with patch("src.acquisition.navigation_pipeline.LidarSensor", return_value=lidar), \
             patch("src.acquisition.navigation_pipeline.ImuSensor", return_value=imu):
            with NavigationPipeline("manifest", "imu") as pipeline:
                first, second, third = pipeline.read(), pipeline.read(), pipeline.read()
                self.assertIsNone(pipeline.read())
                self.assertEqual(pipeline.calibration, lidar.calibration)
        self.assertEqual((first.imu_availability, first.imu_readings), ("initializing", ()))
        self.assertEqual(second.imu_readings, ("sample",))
        self.assertEqual(third.imu_availability, "empty_interval")
        self.assertEqual(imu.read_interval.call_args_list[0].args, (100, 100))
        self.assertEqual(imu.read_interval.call_args_list[1].args, (100, 200))
        lidar.close.assert_called_once()
        imu.close.assert_called_once()

    def test_initialization_and_runtime_failures_close(self):
        lidar = MagicMock()
        lidar.origin_ns = 0
        with patch("src.acquisition.navigation_pipeline.LidarSensor", return_value=lidar), \
             patch("src.acquisition.navigation_pipeline.ImuSensor", side_effect=FileNotFoundError):
            with self.assertRaises(FileNotFoundError):
                NavigationPipeline("manifest", "missing")
        lidar.close.assert_called_once()
        lidar.reset_mock()
        lidar.provenance = {}
        lidar.read.side_effect = FileNotFoundError("missing scan")
        imu = MagicMock()
        with patch("src.acquisition.navigation_pipeline.LidarSensor", return_value=lidar), \
             patch("src.acquisition.navigation_pipeline.ImuSensor", return_value=imu):
            pipeline = NavigationPipeline("manifest", "imu")
            with self.assertRaises(FileNotFoundError):
                pipeline.read()
        lidar.close.assert_called_once()
        imu.close.assert_called_once()

    def test_playback_speed(self):
        lidar, imu = MagicMock(), MagicMock()
        lidar.origin_ns = 0
        lidar.provenance = {}
        lidar.read.side_effect = [SimpleNamespace(timestamp_ns=0, relative_timestamp_ns=0),
                                  SimpleNamespace(timestamp_ns=1000000000, relative_timestamp_ns=1000000000)]
        imu.read_interval.return_value = []
        with patch("src.acquisition.navigation_pipeline.LidarSensor", return_value=lidar), \
             patch("src.acquisition.navigation_pipeline.ImuSensor", return_value=imu), \
             patch("src.acquisition.navigation_pipeline.time.monotonic", side_effect=[100, 100, 100.1]), \
             patch("src.acquisition.navigation_pipeline.time.sleep") as sleep:
            with NavigationPipeline("manifest", "imu", playback_speed=2, real_time=True) as pipeline:
                pipeline.read()
                pipeline.read()
        self.assertAlmostEqual(sleep.call_args.args[0], 0.4)


if __name__ == "__main__":
    unittest.main()
