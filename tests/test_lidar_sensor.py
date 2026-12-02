import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import open3d as o3d

from src.acquisition.lidar_sensor import LidarSensor, _pcd_range


class LidarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.scan = self.root / "scan.pcd"
        cloud = o3d.geometry.PointCloud()
        cloud.points = o3d.utility.Vector3dVector(np.array([[0., 0., 0.], [1., 2., 3.]]))
        self.assertTrue(o3d.io.write_point_cloud(str(self.scan), cloud, write_ascii=True))
        self.manifest = self.root / "manifest.json"
        self.data = {"dataset": "test", "scans": [{"path": str(self.scan), "seconds": 1583836591,
                                                     "nanoseconds": 182590976, "point_count": 2}]}
        self.write_manifest()

    def write_manifest(self):
        self.manifest.write_text(json.dumps(self.data), encoding="utf-8")

    def test_lazy_loading_and_timestamp(self):
        original = o3d.io.read_point_cloud
        with patch("src.acquisition.lidar_sensor.o3d.io.read_point_cloud", wraps=original) as read:
            with LidarSensor(self.manifest) as sensor:
                read.assert_not_called()
                scan = sensor.read()
                self.assertEqual(scan.timestamp_ns, 1583836591182590976)
                self.assertEqual(scan.relative_timestamp_ns, 0)
                self.assertEqual(scan.point_count, 2)
                self.assertIsNone(scan.zero_range_returns)
                self.assertEqual(scan.nonfinite_points, 0)
                self.assertIsNone(sensor.read())
                read.assert_called_once()

    def test_missing_and_bad_manifest(self):
        self.data["scans"][0]["path"] = str(self.root / "missing.pcd")
        self.write_manifest()
        with LidarSensor(self.manifest) as sensor, self.assertRaises(FileNotFoundError):
            sensor.read()
        self.data["scans"][0]["nanoseconds"] = 1000000000
        self.write_manifest()
        with self.assertRaises(ValueError):
            LidarSensor(self.manifest)

    def test_binary_range_and_truncation(self):
        path = self.root / "ranges.pcd"
        header = (b"VERSION 0.7\nFIELDS x range\nSIZE 4 4\nTYPE F U\n"
                  b"COUNT 1 1\nWIDTH 3\nHEIGHT 1\nPOINTS 3\nDATA binary\n")
        data = np.array([(0, 0), (1, 12), (2, 0)], dtype=[("x", "<f4"), ("range", "<u4")])
        path.write_bytes(header + data.tobytes())
        self.assertEqual(_pcd_range(path, 3), 2)
        path.write_bytes(header + data.tobytes()[:-2])
        with self.assertRaises(ValueError):
            _pcd_range(path, 3)


if __name__ == "__main__":
    unittest.main()
