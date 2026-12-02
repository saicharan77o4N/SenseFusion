import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from src.acquisition.video_sensor import SensorFrame
from src.perception.thermal_detector import ThermalDetector


class ThermalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "config.json"
        self.config = {"palette_mode": "ordered_lut", "palette_provenance": "synthetic order for test only",
                       "ordered_palette_bgr": [[0, 0, 0], [255, 255, 255]], "max_color_distance": 5,
                       "threshold": 0.8, "min_area_pixels": 4, "morphology_kernel": 1,
                       "inference_hz": 5, "exclude_rectangles_normalized": []}
        self.write()

    def write(self):
        self.path.write_text(json.dumps(self.config), encoding="utf-8")

    def test_components_and_preserved_image(self):
        frame = np.zeros((20, 20, 3), np.uint8)
        frame[5:9, 6:11] = 255
        frame[0, 0] = 255
        before = frame.copy()
        detector = ThermalDetector(self.path)
        result = detector.process(SensorFrame("thermal", 0, 0, frame))
        self.assertEqual(result.status, "success")
        self.assertEqual(len(result.candidates), 1)
        self.assertEqual(result.candidates[0].bbox_xyxy, (6, 5, 11, 9))
        self.assertEqual(result.candidates[0].pixel_area, 20)
        self.assertEqual(result.candidates[0].relative_intensity_mean, 1)
        np.testing.assert_array_equal(frame, before)
        self.assertEqual(detector.process(SensorFrame("thermal", 1, 0.1, frame)).status, "skipped")
        self.assertEqual(detector.process(SensorFrame("thermal", 2, 0.2, frame)).status, "success")
        self.assertEqual(detector.process(None).status, "unavailable")
        self.assertEqual(detector.process(SensorFrame("thermal", 3, 0.0, frame)).status, "error")

    def test_unverified_withholds_candidates_and_invalid_frame(self):
        self.config.update(palette_mode="unverified", ordered_palette_bgr=[])
        self.write()
        detector = ThermalDetector(self.path)
        result = detector.process(SensorFrame("thermal", 0, 0, np.full((10, 10, 3), 255, np.uint8)))
        self.assertFalse(result.candidates)
        self.assertIn("withheld", result.limitations[-1])
        self.assertEqual(detector.process(SensorFrame("x", 0, 0, None)).status, "error")

    def test_exclusion_and_invalid_configuration(self):
        self.config["exclude_rectangles_normalized"] = [[0, 0, 0.5, 1]]
        self.write()
        result = ThermalDetector(self.path).process(SensorFrame("thermal", 0, 0, np.full((10, 10, 3), 255, np.uint8)))
        self.assertEqual(result.candidates[0].bbox_xyxy, (5, 0, 10, 10))
        self.assertEqual(result.quality["excluded_fraction"], 0.5)
        self.config["morphology_kernel"] = 2
        self.write()
        with self.assertRaises(ValueError):
            ThermalDetector(self.path)


if __name__ == "__main__":
    unittest.main()
