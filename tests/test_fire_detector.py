import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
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

    def ort_fixture(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / "config").mkdir()
        model = root / "model.onnx"
        model.write_bytes(b"fake")
        config = {"model_path": "model.onnx", "sha256": hashlib.sha256(b"fake").hexdigest(),
                  "model_source": "fixture", "model_version": "fixture", "license": "fixture", "device": "cpu",
                  "class_names": ["smoke", "fire"], "confidence": {"fire": .4, "smoke": .5},
                  "image_size": 640, "model_input_size": 640, "iou_threshold": .7, "inference_hz": 2}
        path = root / "config/fire.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        ort = MagicMock()
        ort.get_available_providers.return_value = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        session = ort.InferenceSession.return_value
        session.get_inputs.return_value = [SimpleNamespace(name="images", shape=[1, 3, 640, 640], type="tensor(float)")]
        session.get_outputs.return_value = [SimpleNamespace(name="output0")]
        return path, ort, session

    def test_explicit_cuda_requires_provider_and_refuses_session_fallback(self):
        path, ort, session = self.ort_fixture()
        torch = SimpleNamespace(__file__=str(path.parent / "torch/__init__.py"),
                                cuda=SimpleNamespace(is_available=lambda: True))
        with patch.dict("sys.modules", {"torch": torch, "onnxruntime": ort}):
            session.get_providers.return_value = ["CPUExecutionProvider"]
            with self.assertRaisesRegex(RuntimeError, "requested CUDAExecutionProvider"):
                FireDetector(path, backend="ort_cuda")
            session.disable_fallback.assert_called_once()
            ort.get_available_providers.return_value = ["CPUExecutionProvider"]
            with self.assertRaisesRegex(RuntimeError, "provider unavailable"):
                FireDetector(path, backend="ort_cuda")
            ort.InferenceSession.assert_called_once()
            providers = ort.InferenceSession.call_args.kwargs["providers"]
            self.assertEqual(providers[0], ("CUDAExecutionProvider", {"device_id": "0", "use_tf32": "0"}))
            self.assertTrue(ort.preload_dlls.call_args.kwargs["directory"].endswith(str(Path("torch/lib"))))
        with self.assertRaisesRegex(ValueError, "Unsupported FireWatch backend"):
            FireDetector(path, backend="unknown")

    def test_backend_parity_and_cpu_session_selection(self):
        path, ort, session = self.ort_fixture()
        raw = np.array([[[160, 160, 160], [160, 160, 160], [80, 80, 80], [80, 80, 80],
                         [.55, .549, .499], [.1, .1, .1]]], np.float32)
        session.get_providers.return_value = ["CPUExecutionProvider"]
        session.run.return_value = [raw]
        frame = SensorFrame("rgb", 1, 0., np.zeros((640, 640, 3), np.uint8))
        with patch.dict("sys.modules", {"onnxruntime": ort}), patch(
            "src.perception.fire_detector.cv2.dnn.readNetFromONNX"
        ) as loader:
            loader.return_value.forward.return_value = raw
            default = FireDetector(path)
            backend = FireDetector(path, backend="ort_cpu")
            first, second = default.infer(frame), backend.infer(frame)
            a, b = first.detections[0], second.detections[0]
            self.assertEqual((a.label, a.confidence, a.bbox_xyxy), (b.label, b.confidence, b.bbox_xyxy))
            self.assertEqual(len(second.detections), 1)
            self.assertEqual(b.model_provenance["backend"], "ort_cpu")
            np.testing.assert_array_equal(loader.return_value.setInput.call_args.args[0],
                                          session.run.call_args.args[1]["images"])
            self.assertEqual(ort.InferenceSession.call_args.kwargs["providers"], ["CPUExecutionProvider"])
            ort.preload_dlls.assert_not_called()

    def test_cuda_binding_and_execution_failure_remain_explicit(self):
        path, ort, session = self.ort_fixture()
        torch = SimpleNamespace(__file__=str(path.parent / "torch/__init__.py"),
                                cuda=SimpleNamespace(is_available=lambda: True))
        session.get_providers.return_value = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        binding = session.io_binding.return_value
        binding.copy_outputs_to_cpu.return_value = [np.zeros((1, 6, 1), np.float32)]
        image = np.zeros((78, 89, 3), np.uint8)
        with patch.dict("sys.modules", {"torch": torch, "onnxruntime": ort}):
            detector = FireDetector(path, backend="ort_cuda")
            self.assertEqual(detector.infer(SensorFrame("rgb", 0, 0., image)).status, "success")
            binding.bind_output.assert_called_once_with("output0", "cuda", 0)
            binding.synchronize_inputs.assert_called_once()
            binding.synchronize_outputs.assert_called_once()
            self.assertEqual(detector.infer(SensorFrame("rgb", 1, .49, image)).status, "skipped")
            session.run_with_iobinding.side_effect = RuntimeError("GPU failure")
            error = detector.infer(SensorFrame("rgb", 2, .5, image))
            self.assertEqual(error.status, "error")
            self.assertIn("GPU failure", error.error)
            session.run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
