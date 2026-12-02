import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from src.acquisition.radiometric_sensor import read_radiometric_tiff


class RadiometricSensorTests(unittest.TestCase):
    def test_float_precision_and_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'sample.tiff'
            original = np.array([[1.234567, -40.558937], [float('nan'), 573.123]], np.float32)
            self.assertTrue(cv2.imwrite(str(path), original))
            frame = read_radiometric_tiff(path, 'thermal', 'test source', '2022:10:25 17:00:00')
            np.testing.assert_array_equal(frame.temperature_c, original)
            self.assertEqual(frame.temperature_c.dtype, np.float32)
            self.assertEqual(frame.timestamp, '2022:10:25 17:00:00')
            self.assertEqual(frame.units, 'Celsius')
            self.assertEqual(frame.provenance, 'test source')

    def test_invalid_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'bad.tiff'
            self.assertTrue(cv2.imwrite(str(path), np.zeros((4, 4), np.uint8)))
            with self.assertRaises(ValueError):
                read_radiometric_tiff(path, 'thermal', 'source')
            with self.assertRaises(FileNotFoundError):
                read_radiometric_tiff(Path(tmp) / 'missing.tiff', 'thermal', 'source')


if __name__ == '__main__':
    unittest.main()
