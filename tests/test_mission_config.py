import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.acquisition.mission_config import load_config
from src.acquisition.mission_loader import build_pipeline, preflight


class MissionConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / "config" / "missions" / "test.json"
        self.config.parent.mkdir(parents=True)
        for name in ("manifest.json", "imu.csv", "gps.csv"):
            (self.root / name).write_text("placeholder")
        self.data = {"schema_version": 1, "mission_id": "test", "mission_type": "navigation", "project_root": "../..",
                     "paths": {"lidar_manifest": "manifest.json", "imu": "imu.csv", "gps": "gps.csv"},
                     "playback": {"speed": 1, "real_time": False}, "freshness": {"gps_ns": 100},
                     "coordinate_frames": {"lidar": "os1_lidar", "gps": "test frame"}, "provenance": "test"}
        self.write()

    def write(self):
        self.config.write_text(json.dumps(self.data))

    def test_relative_root_independent_of_cwd(self):
        config = load_config(self.config)
        self.assertEqual(config["resolved_root"], self.root.resolve())
        self.assertEqual(config["resolved_paths"]["imu"], (self.root / "imu.csv").resolve())

    def test_invalid_and_missing(self):
        for field, value in (("schema_version", 2), ("mission_type", "unknown"), ("project_root", "")):
            old = self.data[field]
            self.data[field] = value
            self.write()
            with self.subTest(field=field), self.assertRaises(ValueError):
                load_config(self.config)
            self.data[field] = old
        self.data["paths"]["imu"] = "missing.csv"
        self.write()
        with self.assertRaisesRegex(ValueError, "imu"):
            load_config(self.config)

    def test_build_navigation_passes_project_root_and_optional_gps(self):
        del self.data["paths"]["gps"]
        self.write()
        with patch("src.acquisition.mission_loader.preflight") as check, patch("src.acquisition.mission_loader.NavigationPipeline") as pipeline:
            result = build_pipeline(self.config)
        check.assert_called_once()
        self.assertIs(result, pipeline.return_value)
        self.assertIsNone(pipeline.call_args.kwargs["gps_path"])
        self.assertEqual(pipeline.call_args.kwargs["project_root"], self.root.resolve())

    def test_preflight_reports_bad_manifest(self):
        with self.assertRaisesRegex(ValueError, "preflight"):
            preflight(load_config(self.config))

    def test_fire_constructor_failure_closes_video(self):
        from unittest.mock import MagicMock
        video = MagicMock()
        config = {"mission_type": "fire", "resolved_paths": {k: Path(k) for k in ("rgb", "thermal", "gas", "temperature", "audio")},
                  "resolved_root": self.root, "playback": {"speed": 1, "real_time": False},
                  "synchronization": {"mode": "disabled", "manual_offset": 0, "tolerance": 0.02},
                  "audio": {"window_seconds": 1, "hop_seconds": 0.5, "offset_seconds": 0, "provenance": {"source": "simulated"}},
                  "freshness": {"gas_seconds": 2, "temperature_seconds": 2, "audio_seconds": 1}}
        with patch("src.acquisition.mission_loader.load_config", return_value=config), \
             patch("src.acquisition.mission_loader.preflight"), \
             patch("src.acquisition.mission_loader.AcquisitionPipeline", return_value=video), \
             patch("src.acquisition.mission_loader.EnvironmentPipeline", side_effect=ValueError("bad data")):
            with self.assertRaises(ValueError):
                build_pipeline(self.config)
        video.close.assert_called_once()
