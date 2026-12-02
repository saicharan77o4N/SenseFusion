import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.acquisition.gps_sensor import GpsSensor
from src.acquisition.navigation_pipeline import NavigationPipeline
from src.acquisition.simulate_gps import generate


class GpsTests(unittest.TestCase):
    def setUp(self):
        import json
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        reference = root / "ref.csv"
        reference.write_text("#sec,nsec,x,y,z\n100,0,0,0,0\n102,0,2,2,2\n")
        manifest = root / "manifest.json"
        manifest.write_text(json.dumps({"first_timestamp_ns": 100000000000, "last_timestamp_ns": 102000000000}))
        self.path = root / "gps.csv"
        generate(reference, manifest, self.path, sampling_hz=1)
        self.origin = 100000000000

    def test_causal_freshness_and_stale(self):
        with GpsSensor(self.path, self.origin, max_age_ns=500000000) as gps:
            self.assertEqual(gps.read_at(self.origin - 1).state, "unavailable")
            first = gps.read_at(self.origin)
            self.assertEqual(first.state, "new")
            self.assertEqual(gps.read_at(self.origin + 1).reading.measurement_id, first.reading.measurement_id)
            self.assertEqual(gps.read_at(self.origin + 600000000).state, "stale")
            self.assertEqual(gps.read_at(self.origin + 1000000000).reading.relative_timestamp_ns, 1000000000)
            with self.assertRaises(ValueError):
                gps.read_at(self.origin)

    def test_bad_origin_and_malformed(self):
        with self.assertRaises(ValueError):
            GpsSensor(self.path, self.origin + 1)
        self.path.write_text("wrong,header\n1,2\n")
        with self.assertRaises(ValueError):
            GpsSensor(self.path, self.origin)

    def test_optional_navigation(self):
        from types import SimpleNamespace
        lidar, imu = MagicMock(), MagicMock()
        lidar.origin_ns, lidar.provenance, lidar.calibration = self.origin, {}, []
        lidar.read.side_effect = [SimpleNamespace(timestamp_ns=self.origin, relative_timestamp_ns=0), None]
        imu.read_interval.return_value = []
        with patch("src.acquisition.navigation_pipeline.LidarSensor", return_value=lidar), patch("src.acquisition.navigation_pipeline.ImuSensor", return_value=imu):
            with NavigationPipeline("manifest", "imu", gps_path=self.path) as pipeline:
                self.assertEqual(pipeline.read().gps.state, "new")
                self.assertIsNone(pipeline.read())
            self.assertTrue(pipeline.gps._closed)
