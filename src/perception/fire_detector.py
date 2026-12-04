"""Fire/smoke ONNX inference with shared preprocessing and decoding."""

import hashlib
import json
import math
from pathlib import Path
import time

import cv2
import numpy as np

from .detection import Detection, DetectionResult

FIREWATCH_BACKENDS = ("opencv_cpu", "ort_cpu", "ort_cuda")


def letterbox(image, size):
    """Letterbox BGR image to a square; return exact resize and padding."""
    h, w = image.shape[:2]
    scale = min(size / w, size / h)
    nw, nh = round(w * scale), round(h * scale)
    nw, nh = max(1, nw), max(1, nh)
    left, top = (size - nw) // 2, (size - nh) // 2
    canvas = np.full((size, size, 3), 114, np.uint8)
    canvas[top:top + nh, left:left + nw] = cv2.resize(image, (nw, nh))
    return canvas, (nw / w, nh / h, left, top)


def decode(raw, image_shape, transform, names, thresholds, iou, *, trace=None):
    """Decode YOLO raw (1, 4+classes, N) output and apply per-class NMS."""
    output = np.asarray(raw)
    if output.ndim != 3 or output.shape[0] != 1 or output.shape[1] != 4 + len(names):
        raise ValueError(f"Unexpected ONNX output shape: {output.shape}")
    if not np.isfinite(output).all():
        raise ValueError("Non-finite ONNX output")
    rows = output[0].T
    scores = rows[:, 4:]
    if np.any(scores < 0) or np.any(scores > 1):
        raise ValueError("Invalid class scores")
    classes = scores.argmax(axis=1)
    confidence = scores[np.arange(len(rows)), classes]
    sx, sy, left, top = transform
    h, w = image_shape[:2]
    out = []
    for cls, name in enumerate(names):
        idx = np.flatnonzero((classes == cls) & (confidence >= thresholds[name]) & (rows[:, 2] > 0) & (rows[:, 3] > 0))
        if trace is not None:
            trace["eligible"].extend((cls, int(index)) for index in idx)
        if not len(idx):
            continue
        xywh = np.column_stack((rows[idx, 0] - rows[idx, 2] / 2, rows[idx, 1] - rows[idx, 3] / 2, rows[idx, 2], rows[idx, 3]))
        keep = cv2.dnn.NMSBoxes(xywh.tolist(), confidence[idx].tolist(), thresholds[name], iou)
        for k in np.asarray(keep).reshape(-1):
            if trace is not None:
                trace["nms_kept"].append((cls, int(idx[int(k)])))
            x, y, bw, bh = xywh[int(k)]
            xyxy = (float(np.clip((x - left) / sx, 0, w)), float(np.clip((y - top) / sy, 0, h)),
                    float(np.clip((x + bw - left) / sx, 0, w)), float(np.clip((y + bh - top) / sy, 0, h)))
            if xyxy[2] > xyxy[0] and xyxy[3] > xyxy[1]:
                out.append((cls, float(confidence[idx[int(k)]]), xyxy))
    return out


class FireDetector:
    """Load one pinned ONNX file once and infer on RGB SensorFrame objects.

    Empty detections do not prove absence of fire or smoke. The
    per-class scores are model outputs, not calibrated probabilities.
    """

    def __init__(self, config_path="config/fire_perception.json", *, backend="opencv_cpu", profile_prefix=None):
        if backend not in FIREWATCH_BACKENDS:
            raise ValueError(f"Unsupported FireWatch backend: {backend}")
        if profile_prefix is not None and backend == "opencv_cpu":
            raise ValueError("Provider profiling requires ONNX Runtime")
        path = Path(config_path).resolve(strict=True)
        config = json.loads(path.read_text(encoding="utf-8"))
        model_path = (path.parent.parent / config["model_path"]).resolve(strict=True)
        if model_path.suffix.lower() != ".onnx":
            raise ValueError("Only ONNX models are supported")
        if hashlib.sha256(model_path.read_bytes()).hexdigest() != config["sha256"].lower():
            raise ValueError("ONNX model checksum mismatch")
        self.names, self.thresholds = config["class_names"], config["confidence"]
        self.size, self.iou, rate = config["image_size"], config["iou_threshold"], config["inference_hz"]
        if sorted(self.names) != ["fire", "smoke"] or len(self.names) != 2 or set(self.thresholds) != set(self.names):
            raise ValueError("Explicit fire and smoke class mappings are required")
        if isinstance(self.size, bool) or not isinstance(self.size, int) or self.size <= 0 or not isinstance(rate, (int, float)) or isinstance(rate, bool) or not math.isfinite(rate) or rate <= 0:
            raise ValueError("Invalid input resolution or inference frequency")
        if self.size != config["model_input_size"]:
            raise ValueError("Configured image size must match the static ONNX input size")
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1 for v in [self.iou, *self.thresholds.values()]):
            raise ValueError("Invalid confidence or IoU threshold")
        if config["device"] != "cpu":
            raise ValueError("OpenCV DNN backend currently supports CPU only")
        self.backend = backend
        self.device = "cuda:0" if backend == "ort_cuda" else "cpu"
        self.interval = 1 / rate
        self.provenance = {k: config[k] for k in ("model_source", "model_version", "sha256", "license")}
        self.provenance["backend"] = backend
        started = time.perf_counter()
        if backend == "opencv_cpu":
            self.net = cv2.dnn.readNetFromONNX(str(model_path))
            self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
            self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
        else:
            self._open_ort(model_path, profile_prefix)
        self.load_time_ms = (time.perf_counter() - started) * 1000
        self._last_seen, self._last_inference = {}, {}

    def _open_ort(self, path, profile_prefix):
        if self.backend == "ort_cuda":
            import torch

            if not torch.cuda.is_available():
                raise RuntimeError("FireWatch CUDA requested but PyTorch cannot access CUDA device 0")
        import onnxruntime as ort

        self._ort = ort
        options = ort.SessionOptions()
        if profile_prefix is not None:
            options.enable_profiling = True
            options.profile_file_prefix = str(profile_prefix)
        providers = ["CPUExecutionProvider"]
        expected = providers[0]
        if self.backend == "ort_cuda":
            expected = "CUDAExecutionProvider"
            if expected not in ort.get_available_providers():
                raise RuntimeError("FireWatch CUDA provider unavailable. Launch with the isolated GPU overlay.")
            ort.preload_dlls(directory=str(Path(torch.__file__).resolve().parent / "lib"))
            providers.insert(0, (expected, {"device_id": "0", "use_tf32": "0"}))
        self.session = ort.InferenceSession(str(path), sess_options=options, providers=providers)
        self.session.disable_fallback()
        if self.session.get_providers()[0] != expected:
            raise RuntimeError(f"FireWatch requested {expected} but session providers are {self.session.get_providers()}")
        (input_node,) = self.session.get_inputs()
        (output_node,) = self.session.get_outputs()
        if input_node.shape != [1, 3, self.size, self.size] or input_node.type != "tensor(float)":
            raise ValueError("Unexpected FireWatch ONNX input")
        self._input_name, self._output_name = input_node.name, output_node.name

    def prepare(self, image):
        padded, transform = letterbox(image, self.size)
        return cv2.dnn.blobFromImage(padded, 1 / 255.0, swapRB=True), transform

    def forward(self, blob, timings=None):
        """Run the shared FP32 tensor. CUDA uses explicit, synchronized transfers."""
        started = time.perf_counter()
        if self.backend == "opencv_cpu":
            self.net.setInput(blob)
            raw = self.net.forward()
        elif self.backend == "ort_cpu":
            raw = self.session.run([self._output_name], {self._input_name: blob})[0]
        else:
            binding = self.session.io_binding()
            gpu_input = self._ort.OrtValue.ortvalue_from_numpy(blob, "cuda", 0)
            binding.bind_ortvalue_input(self._input_name, gpu_input)
            binding.bind_output(self._output_name, "cuda", 0)
            binding.synchronize_inputs()
            transferred = time.perf_counter()
            self.session.run_with_iobinding(binding)
            binding.synchronize_outputs()
            inferred = time.perf_counter()
            (raw,) = binding.copy_outputs_to_cpu()
            if timings is not None:
                timings.update(h2d_ms=(transferred - started) * 1000, inference_ms=(inferred - transferred) * 1000,
                               d2h_ms=(time.perf_counter() - inferred) * 1000)
            return raw
        if timings is not None:
            timings.update(inference_ms=(time.perf_counter() - started) * 1000)
        return raw

    def decode_output(self, raw, image_shape, transform, *, trace=None):
        return decode(raw, image_shape, transform, self.names, self.thresholds, self.iou, trace=trace)

    def infer(self, frame):
        if frame is None:
            return DetectionResult("unavailable")
        try:
            timestamp = float(frame.timestamp_seconds)
            if not math.isfinite(timestamp) or not frame.sensor_id:
                raise ValueError("Invalid sensor or timestamp")
            previous = self._last_seen.get(frame.sensor_id)
            if previous is not None and timestamp < previous:
                raise ValueError("Frame timestamps must be nondecreasing")
            self._last_seen[frame.sensor_id] = timestamp
            last = self._last_inference.get(frame.sensor_id)
            if last is not None and timestamp - last < self.interval - 1e-9:
                return DetectionResult("skipped")
            image = frame.frame
            if not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim != 3 or image.shape[2] != 3 or not image.size:
                raise ValueError("Expected non-empty uint8 BGR image")
            start = time.perf_counter()
            blob, transform = self.prepare(image)
            rows = self.decode_output(self.forward(blob), image.shape, transform)
            detections = tuple(Detection(c, self.names[c], confidence, box, frame.sensor_id, timestamp, dict(self.provenance))
                               for c, confidence, box in rows)
            elapsed = (time.perf_counter() - start) * 1000
            self._last_inference[frame.sensor_id] = timestamp
            return DetectionResult("success", detections, elapsed)
        except Exception as exc:
            return DetectionResult("error", error=f"{type(exc).__name__}: {exc}")
