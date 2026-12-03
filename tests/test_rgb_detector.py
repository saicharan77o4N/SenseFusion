"""Offline detector tests with a mocked model and no CUDA requirement."""

import hashlib
from dataclasses import replace
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

from src.acquisition.video_sensor import SensorFrame
from src.perception.rgb_detector import RGBDetector, draw_detections


class DetectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / "config").mkdir()
        (root / "model.pt").write_bytes(b"model")
        self.path = root / "config" / "perception.json"
        self.config = {"model_path": "model.pt", "sha256": hashlib.sha256(b"model").hexdigest(),
                       "model_source": "official", "model_version": "test", "classes": "COCO", "license": "test", "license_url": "test",
                       "confidence": 0.25, "image_size": 640, "target_classes": [0], "inference_hz": 5,
                       "device": "cuda:0", "allow_cpu_fallback": True}
        self.write_config()
        self.model = MagicMock()
        self.model.names = {0: "person"}
        box = MagicMock()
        box.cls.item.return_value = 0
        box.conf.item.return_value = 0.9
        box.xyxy = np.array([[1, 2, 8, 9]])
        self.model.predict.return_value = [MagicMock(boxes=[box])]

    def write_config(self):
        self.path.write_text(json.dumps(self.config), encoding="utf-8")

    def test_inference_throttling_and_frame_copy(self):
        with patch("src.perception.rgb_detector.YOLO", return_value=self.model) as factory, \
             patch("src.perception.rgb_detector.torch.cuda.is_available", return_value=False):
            detector = RGBDetector(self.path)
            image = np.zeros((20, 20, 3), dtype=np.uint8)
            self.assertEqual(detector.device, "cpu")
            self.assertEqual(detector.infer(None).status, "unavailable")
            result = detector.infer(SensorFrame("rgb", 0, 0.0, image))
            self.assertEqual(result.status, "success")
            self.assertEqual(result.detections[0].label, "person")
            self.assertEqual(result.detections[0].bbox_xyxy, (1, 2, 8, 9))
            self.assertFalse(np.shares_memory(self.model.predict.call_args.kwargs["source"], image))
            self.assertEqual(detector.infer(SensorFrame("rgb", 1, 0.1, image)).status, "skipped")
            self.assertEqual(detector.infer(SensorFrame("rgb", 2, 0.2, image)).status, "success")
            self.assertEqual(detector.infer(SensorFrame("rgb", 3, 0.0, image)).status, "error")
            self.assertEqual(factory.call_count, 1)
            annotated = draw_detections(image, result.detections)
            self.assertFalse(np.any(image))
            self.assertTrue(np.any(annotated))

    def test_empty_result_error_and_retry(self):
        with patch("src.perception.rgb_detector.YOLO", return_value=self.model), \
             patch("src.perception.rgb_detector.torch.cuda.is_available", return_value=False):
            detector = RGBDetector(self.path)
            frame = SensorFrame("rgb", 0, 1, np.zeros((12, 12, 3), np.uint8))
            self.model.predict.side_effect = [RuntimeError("failed"), [MagicMock(boxes=[])]]
            self.assertEqual(detector.infer(frame).status, "error")
            result = detector.infer(frame)
            self.assertEqual(result.status, "success")
            self.assertEqual(result.detections, ())

    def test_revised_same_frame_is_throttled_without_old_detections(self):
        with patch('src.perception.rgb_detector.YOLO',return_value=self.model), patch('src.perception.rgb_detector.torch.cuda.is_available',return_value=False):
            detector=RGBDetector(self.path)
            frame=SensorFrame('rgb',0,0.,np.ones((20,20,3),dtype=np.uint8))
            self.assertEqual(detector.infer(frame).status,'success')
            revised=replace(frame,frame=np.zeros_like(frame.frame),content_revision='failure')
            result=detector.infer(revised)
            self.assertEqual(result.status,'skipped')
            self.assertEqual(result.detections,())
            self.assertEqual(detector.infer(frame).status,'skipped')
            self.assertEqual(detector.infer(replace(frame,frame_index=1,timestamp_seconds=.2)).status,'success')

    def test_checksum_and_cuda_policy(self):
        self.config["sha256"] = "0" * 64
        self.write_config()
        with self.assertRaises(ValueError):
            RGBDetector(self.path)
        self.config["sha256"] = hashlib.sha256(b"model").hexdigest()
        self.config["allow_cpu_fallback"] = False
        self.write_config()
        with patch("src.perception.rgb_detector.torch.cuda.is_available", return_value=False), self.assertRaises(RuntimeError):
            RGBDetector(self.path)


if __name__ == "__main__":
    unittest.main()
