import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from src.acquisition.radiometric_sensor import RadiometricFrame
from src.perception.radiometric_detector import RadiometricDetector


class RadiometricDetectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        path = Path(self.temp.name) / 'config.json'
        path.write_text(json.dumps({'threshold_c':80, 'approximate_saturation_c':500,
            'questionable_values_c':[-40.558937], 'questionable_atol_c':0.00001,
            'min_area_pixels':4, 'morphology_kernel':1}), encoding='utf-8')
        self.detector = RadiometricDetector(path)

    def frame(self, array):
        return RadiometricFrame('thermal', 'synthetic.tiff', array, 'source time', 'synthetic')

    def test_regions_quality_and_preservation(self):
        array = np.full((10, 12), 20, np.float32)
        array[2:5, 3:7] = 100
        array[2, 3] = 600
        array[0, 0] = np.nan
        array[0, 1] = -40.558937
        before = array.copy()
        result = self.detector.process(self.frame(array))
        self.assertEqual(result.status, 'success')
        self.assertEqual(result.candidates[0].bbox_xyxy, (3, 2, 7, 5))
        self.assertEqual(result.candidates[0].pixel_area, 12)
        self.assertEqual(result.candidates[0].saturated_pixels, 1)
        self.assertEqual(result.candidates[0].valid_max_c, 100)
        self.assertEqual(result.candidates[0].observed_max_c, 600)
        self.assertEqual(result.quality['questionable_pixels'], 2)
        self.assertEqual(result.quality['nonfinite_pixels'], 1)
        self.assertTrue(result.saturated_mask[2, 3])
        self.assertFalse(result.valid_mask[2, 3])
        self.assertTrue(result.questionable_mask[0, 1])
        np.testing.assert_array_equal(array, before)

    def test_empty_unavailable_and_invalid(self):
        result = self.detector.process(self.frame(np.zeros((10, 10), np.float32)))
        self.assertEqual(result.status, 'success')
        self.assertEqual(result.candidates, ())
        self.assertFalse(result.hotspot_mask.any())
        self.assertEqual(self.detector.process(None).status, 'unavailable')
        self.assertEqual(self.detector.process(self.frame(np.zeros((10, 10), np.uint8))).status, 'error')

    def test_threshold_cannot_exceed_saturation_limit(self):
        with self.assertRaises(ValueError):
            RadiometricDetector(threshold_c=600)

    def test_morphology_removes_isolated_noise(self):
        config = Path(self.temp.name) / 'config.json'
        data = json.loads(config.read_text(encoding='utf-8'))
        data['morphology_kernel'] = 3
        config.write_text(json.dumps(data), encoding='utf-8')
        image = np.zeros((20, 20), np.float32)
        image[4:9, 5:10] = 120
        image[15, 15] = 120
        result = RadiometricDetector(config).process(self.frame(image))
        self.assertEqual(len(result.candidates), 1)
        self.assertEqual(result.candidates[0].pixel_area, 25)
        self.assertEqual(result.hotspot_mask[15, 15], 0)

    def test_only_above_range_stats_are_not_reported_as_exact(self):
        image = np.full((3, 3), 600, np.float32)
        result = self.detector.process(self.frame(image))
        self.assertIsNone(result.candidates[0].valid_max_c)
        self.assertEqual(result.candidates[0].saturated_pixels, 9)


if __name__ == '__main__':
    unittest.main()
