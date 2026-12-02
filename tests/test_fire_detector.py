import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

from src.acquisition.video_sensor import SensorFrame
from src.perception.fire_detector import FireDetector, decode, letterbox


class FireDetectorTests(unittest.TestCase):
    def test_letterbox_and_classwise_nms(self):
        image = np.zeros((100, 200, 3), np.uint8)
        padded, transform = letterbox(image, 320)
        self.assertEqual(padded.shape, (320, 320, 3))
        self.assertEqual(transform, (1.6, 1.6, 0, 80))
        # Two overlapping fire boxes and one smoke box at the same location.
        raw = np.array([[[160, 160, 160], [160, 160, 160], [160, 160, 160], [80, 80, 80],
                         [0.9, 0.8, 0.1], [0.1, 0.2, 0.95]]], dtype=np.float32)
        result = decode(raw, image.shape, transform, ["fire", "smoke"], {"fire": 0.3, "smoke": 0.3}, 0.5)
        self.assertEqual(len(result), 2)
        self.assertEqual({r[0] for r in result}, {0, 1})
        np.testing.assert_allclose(result[0][2], (50, 25, 150, 75))
        with self.assertRaises(ValueError):
            decode(np.full((1, 6, 1), np.nan), image.shape, transform, ["fire", "smoke"], {"fire": 0.3, "smoke": 0.3}, 0.5)

    def test_mocked_states_throttle_and_image_preservation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "config").mkdir()
            (root / "model.onnx").write_bytes(b"fake")
            config = {"model_path": "model.onnx", "sha256": hashlib.sha256(b"fake").hexdigest(),
                      "model_source": "test", "model_version": "test", "license": "test", "device": "cpu",
                      "class_names": ["fire", "smoke"], "confidence": {"fire": 0.3, "smoke": 0.3},
                      "image_size": 320, "model_input_size": 320, "iou_threshold": 0.5, "inference_hz": 5}
            path = root / "config/test.json"
            path.write_text(json.dumps(config))
            net = MagicMock()
            net.forward.return_value = np.zeros((1, 6, 10), dtype=np.float32)
            image = np.zeros((100, 200, 3), dtype=np.uint8)
            with patch("src.perception.fire_detector.cv2.dnn.readNetFromONNX", return_value=net) as loader:
                detector = FireDetector(path)
                self.assertEqual(detector.infer(None).status, "unavailable")
                self.assertEqual(detector.infer(SensorFrame("rgb", 0, 0, image)).status, "success")
                self.assertEqual(detector.infer(SensorFrame("rgb", 1, 0.1, image)).status, "skipped")
                net.forward.side_effect = RuntimeError("inference failed")
                self.assertEqual(detector.infer(SensorFrame("rgb", 2, 0.2, image)).status, "error")
                self.assertFalse(np.any(image))
                loader.assert_called_once()


if __name__ == "__main__":
    unittest.main()
