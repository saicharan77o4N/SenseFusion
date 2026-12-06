from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import cv2
import numpy as np

from src.perception.detection import DetectionResult
from src.runtime.imported_rgb import create_imported_runtime, import_rgb, manifest
from src.runtime.ignite_perception import IgnitePerception


class ImportTest(unittest.TestCase):
    def test_invalid_file_and_unsafe_id(self):
        with TemporaryDirectory() as root:
            with self.assertRaisesRegex(ValueError, 'MP4 container'):
                import_rgb('Test', BytesIO(bytes(32)), 32, Path(root))
            with self.assertRaises(FileNotFoundError):
                manifest('../foreign', Path(root))
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_imported_rgb_runtime_and_dropout(self):
        with TemporaryDirectory() as root:
            store = Path(root) / 'imports'
            path = Path(root) / 'camera.mp4'
            writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'mp4v'), 10, (64, 48))
            self.assertTrue(writer.isOpened())
            image = np.random.default_rng(43).integers(0, 255, (48, 64, 3), dtype=np.uint8)
            for _ in range(12):
                writer.write(image)
            writer.release()
            with path.open('rb') as data:
                imported = import_rgb('Import test', data, path.stat().st_size, store)
            self.assertEqual(manifest(imported['id'], store)[0]['name'], 'Import test')
            detector = SimpleNamespace(infer=lambda frame: DetectionResult('success'))
            runtime = create_imported_runtime(imported['id'], store=store,
                                              perception_factory=lambda: IgnitePerception(detector, detector))
            try:
                runtime.start(paused=True)
                self.assertEqual(runtime.controllable_sensors, ('rgb',))
                first = runtime.step()['current']
                self.assertEqual(first['configured_modalities'], ['rgb'])
                self.assertEqual(first['observations'][0]['perception']['person']['status'], 'success')
                runtime.set_operator_overrides(frozenset({'rgb'}))
                next_tick = runtime.step()['current']
                self.assertIsNone(next_tick['observations'][0]['frames']['rgb'])
                self.assertEqual(next_tick['observations'][0]['perception']['person']['status'], 'unavailable')
            finally:
                runtime.stop()
