import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from src.acquisition.ignite import DURATION_NS, IgniteClip


class IgniteClipTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.clip = self.root / 'clip_0001'
        self.raw = self.root / '0001/raw/thermal'
        self.clip.mkdir()
        self.raw.mkdir(parents=True)
        for name in ('rgb.mp4', 'thermal.mp4'):
            (self.clip / name).touch()
        self.rows = []
        for i in range(75):
            name = f'{i:03}.tiff'
            (self.raw / name).touch()
            self.rows.append(dict(clip_time_s=f'{i}.05', tiff_name=name,
                                  tiff_time_iso=f'time-{i}', aligned_id=f'id-{i}'))
        self.write_manifest()

    def write_manifest(self):
        with (self.clip / 'synchronization.csv').open('w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=('clip_time_s', 'tiff_name', 'tiff_time_iso', 'aligned_id'))
            writer.writeheader()
            writer.writerows(self.rows)

    def test_arrival_identity_age_and_end(self):
        clip = IgniteClip(self.root)
        self.assertIsNone(clip.thermal_at(49_999_999))
        first, age = clip.thermal_at(50_000_000)
        self.assertEqual((first.measurement_id, age), ('id-0', 0))
        held, age = clip.thermal_at(1_000_000_000)
        self.assertIs(held, first)
        self.assertEqual(age, 950_000_000)
        self.assertEqual(clip.thermal_at(1_050_000_000)[0].measurement_id, 'id-1')
        self.assertIsNone(clip.thermal_at(DURATION_NS))

    def test_rejects_bad_samples_and_missing_data(self):
        self.rows[1]['clip_time_s'] = self.rows[0]['clip_time_s']
        self.write_manifest()
        with self.assertRaises(ValueError): IgniteClip(self.root)
        self.rows[1]['clip_time_s'] = '1.05'
        self.rows[1]['tiff_name'] = '../escape.tiff'
        self.write_manifest()
        with self.assertRaises(ValueError): IgniteClip(self.root)
        self.rows[1]['tiff_name'] = 'missing.tiff'
        self.write_manifest()
        with self.assertRaises(FileNotFoundError): IgniteClip(self.root)

    def test_bad_image_and_timestamp_rejected(self):
        clip = IgniteClip(self.root)
        with self.assertRaises(ValueError): clip.read_thermal(clip.samples[0])
        with self.assertRaises(ValueError): clip.thermal_at(-1)
        with self.assertRaises(ValueError): clip.thermal_at(1.0)


if __name__ == '__main__':
    unittest.main()
