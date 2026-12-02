"""Reusable YOLO RGB inference on SensorFrame playback timestamps."""

import hashlib
import json
import math
from pathlib import Path
import time

import cv2
import numpy as np
import torch
from ultralytics import YOLO

from .detection import Detection, DetectionResult


class RGBDetector:
    """Load one model; inference returns structured results without mutating frames.

    A successful empty result does not establish that a person is absent.
    Frame times are estimated playback times, not verified capture timestamps.
    """

    def __init__(self, config_path="config/perception.json"):
        path = Path(config_path).resolve(strict=True)
        config = json.loads(path.read_text(encoding="utf-8"))
        root = path.parent.parent
        weights = (root / config["model_path"]).resolve()
        if not weights.is_file():
            raise FileNotFoundError(f"Model weights not found: {weights}")
        digest = hashlib.sha256(weights.read_bytes()).hexdigest()
        if digest != config["sha256"].lower():
            raise ValueError("Model weights SHA-256 does not match configuration")
        confidence, rate, size = config["confidence"], config["inference_hz"], config["image_size"]
        classes, device, fallback = config["target_classes"], config["device"], config["allow_cpu_fallback"]
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not math.isfinite(confidence) or not 0 <= confidence <= 1:
            raise ValueError("confidence must be between 0 and 1")
        if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not math.isfinite(rate) or rate <= 0:
            raise ValueError("inference_hz must be positive")
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise ValueError("image_size must be a positive integer")
        if not isinstance(classes, list) or not classes or any(isinstance(c, bool) or not isinstance(c, int) or c < 0 for c in classes):
            raise ValueError("target_classes must contain non-negative class IDs")
        if not isinstance(fallback, bool) or not isinstance(device, str) or not (device == "cpu" or device.startswith("cuda:")):
            raise ValueError("device must be cpu or cuda:N; fallback must be boolean")
        if device.startswith("cuda:"):
            try:
                index = int(device.split(":")[1])
                if index < 0:
                    raise ValueError
            except ValueError as exc:
                raise ValueError("device must be cpu or cuda:N") from exc
            if not torch.cuda.is_available() or index >= torch.cuda.device_count():
                if not fallback:
                    raise RuntimeError(f"CUDA device unavailable: {device}")
                device = "cpu"
        self.device = device
        self.device_name = torch.cuda.get_device_name(int(device.split(":")[1])) if device.startswith("cuda:") else "CPU"
        self.confidence, self.image_size, self.classes, self.interval = confidence, size, tuple(classes), 1.0 / rate
        self.provenance = {key: config[key] for key in ("model_source", "model_version", "sha256", "classes", "license", "license_url")}
        self._last_inference = {}
        self._last_seen = {}
        started = time.perf_counter()
        self.model = YOLO(str(weights))
        self.model.to(device)
        if device.startswith("cuda:"):
            torch.cuda.synchronize(device)
        self.load_time_ms = (time.perf_counter() - started) * 1000
        names = self.model.names
        if any(c not in names for c in self.classes):
            raise ValueError("target_classes contains an ID absent from model classes")
        self.class_names = dict(names)
        if "supported_classes" in config and [self.class_names[i] for i in sorted(self.class_names)] != config["supported_classes"]:
            raise ValueError("Configured class names do not match model metadata")

    def infer(self, frame):
        """Infer once per configured playback interval per sensor, or report why not."""
        if frame is None:
            return DetectionResult("unavailable")
        try:
            timestamp = float(frame.timestamp_seconds)
            if not math.isfinite(timestamp) or not frame.sensor_id:
                raise ValueError("Invalid frame timestamp or sensor ID")
            previous = self._last_seen.get(frame.sensor_id)
            if previous is not None and timestamp < previous:
                raise ValueError("Frame timestamps must be nondecreasing per sensor")
            self._last_seen[frame.sensor_id] = timestamp
            last = self._last_inference.get(frame.sensor_id)
            if last is not None and timestamp - last < self.interval - 1e-9:
                return DetectionResult("skipped")
            if not isinstance(frame.frame, np.ndarray) or frame.frame.ndim != 3 or frame.frame.shape[2] != 3 or frame.frame.dtype != np.uint8 or frame.frame.size == 0:
                raise ValueError("RGB input must be a non-empty uint8 BGR image")
            started = time.perf_counter()
            results = self.model.predict(source=frame.frame.copy(), conf=self.confidence, imgsz=self.image_size,
                                         classes=list(self.classes), device=self.device, verbose=False)
            if self.device.startswith("cuda:"):
                torch.cuda.synchronize(self.device)
            latency = (time.perf_counter() - started) * 1000
            boxes = results[0].boxes
            detections = []
            if boxes is not None:
                for box in boxes:
                    class_id = int(box.cls.item())
                    detections.append(Detection(class_id, self.class_names[class_id], float(box.conf.item()),
                                                tuple(float(x) for x in box.xyxy[0].tolist()), frame.sensor_id,
                                                timestamp, dict(self.provenance)))
            self._last_inference[frame.sensor_id] = timestamp
            allocated = torch.cuda.memory_allocated(self.device) if self.device.startswith("cuda:") else None
            peak = torch.cuda.max_memory_allocated(self.device) if self.device.startswith("cuda:") else None
            return DetectionResult("success", tuple(detections), latency, allocated, peak)
        except Exception as exc:
            return DetectionResult("error", error=f"{type(exc).__name__}: {exc}")


def draw_detections(frame, detections):
    """Return an annotated copy; never alter the input image."""
    image = frame.copy()
    for detection in detections:
        x1, y1, x2, y2 = (round(x) for x in detection.bbox_xyxy)
        cv2.rectangle(image, (x1, y1), (x2, y2), (0, 255, 0), 2)
        cv2.putText(image, f"{detection.label} {detection.confidence:.2f}", (x1, max(15, y1 - 5)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1, cv2.LINE_AA)
    return image
