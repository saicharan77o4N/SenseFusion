"""Thermal display analysis with explicit, unverified palette semantics."""

from dataclasses import dataclass
import json
import math
from pathlib import Path
import time
from typing import Optional, Tuple

import cv2
import numpy as np


@dataclass(frozen=True)
class HotspotCandidate:
    bbox_xyxy: Tuple[int, int, int, int]
    pixel_area: int
    image_coverage: float
    relative_intensity_mean: float
    relative_intensity_max: float


@dataclass(frozen=True)
class ThermalEvidence:
    status: str
    sensor_id: Optional[str] = None
    timestamp_seconds: Optional[float] = None
    candidates: tuple = ()
    quality: Optional[dict] = None
    method: str = "unverified"
    provenance: str = ""
    limitations: tuple = ()
    latency_ms: Optional[float] = None
    mask: Optional[np.ndarray] = None
    error: Optional[str] = None


class ThermalDetector:
    """Process a frame only when a caller-supplied ordered palette justifies it.

    Palette order is caller asserted, not independently verified. This does not
    establish temperature, confirmed fire, human presence, or RGB registration.
    """

    def __init__(self, config_path="config/thermal_perception.json"):
        cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
        self.mode = cfg["palette_mode"]
        self.provenance = cfg["palette_provenance"]
        self.threshold = cfg["threshold"]
        self.distance = cfg["max_color_distance"]
        self.area = cfg["min_area_pixels"]
        self.kernel = cfg["morphology_kernel"]
        self.rectangles = cfg["exclude_rectangles_normalized"]
        rate = cfg["inference_hz"]
        if self.mode not in ("unverified", "ordered_lut") or not isinstance(self.provenance, str) or not self.provenance.strip():
            raise ValueError("Invalid palette mode or provenance")
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in (self.threshold, self.distance, rate)) or not 0 <= self.threshold <= 1 or self.distance < 0 or rate <= 0:
            raise ValueError("Invalid thermal thresholds or rate")
        if any(isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in (self.area, self.kernel)) or self.kernel % 2 == 0:
            raise ValueError("Area and odd morphology kernel must be positive integers")
        if not isinstance(self.rectangles, list):
            raise ValueError("Exclusion rectangles must be a list")
        for rect in self.rectangles:
            if not isinstance(rect, list) or len(rect) != 4 or any(isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) for v in rect) or not (0 <= rect[0] < rect[2] <= 1 and 0 <= rect[1] < rect[3] <= 1):
                raise ValueError("Invalid normalized exclusion rectangle")
        palette = cfg["ordered_palette_bgr"]
        if self.mode == "ordered_lut":
            if not isinstance(palette, list) or len(palette) < 2 or any(not isinstance(p, list) or len(p) != 3 or any(isinstance(x, bool) or not isinstance(x, int) or not 0 <= x <= 255 for x in p) for p in palette):
                raise ValueError("Ordered LUT needs at least two BGR colors")
        self.palette = np.asarray(palette, dtype=np.float32).reshape(-1, 3)
        self.interval = 1 / rate
        self._seen, self._processed = {}, {}

    def process(self, frame):
        """Return a diagnostic result; candidates are never confirmed hazards."""
        if frame is None:
            return ThermalEvidence("unavailable")
        try:
            stamp = float(frame.timestamp_seconds)
            if not math.isfinite(stamp) or not frame.sensor_id:
                raise ValueError("Invalid sensor or timestamp")
            if frame.sensor_id in self._seen and stamp < self._seen[frame.sensor_id]:
                raise ValueError("Timestamps must be nondecreasing")
            self._seen[frame.sensor_id] = stamp
            if frame.sensor_id in self._processed and stamp - self._processed[frame.sensor_id] < self.interval - 1e-9:
                return ThermalEvidence("skipped", frame.sensor_id, stamp)
            image = frame.frame
            if not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim != 3 or image.shape[2] != 3 or not image.size:
                raise ValueError("Expected a non-empty uint8 BGR image")
            start = time.perf_counter()
            height, width = image.shape[:2]
            valid = np.ones((height, width), dtype=bool)
            for x1, y1, x2, y2 in self.rectangles:
                valid[int(y1 * height):math.ceil(y2 * height), int(x1 * width):math.ceil(x2 * width)] = False
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            quality = {"grayscale_std": float(gray.std()), "laplacian_variance": float(cv2.Laplacian(gray, cv2.CV_64F).var()),
                       "excluded_fraction": float(1 - valid.mean())}
            mask = np.zeros((height, width), dtype=np.uint8)
            limitations = ["No absolute temperature or verified capture synchronization", "Not confirmed fire or human detection", "No RGB-to-thermal spatial registration"]
            candidates = []
            if self.mode == "ordered_lut":
                # Match each displayed pixel to the closest supplied BGR palette entry.
                pixels = image.astype(np.float32)
                best_distance = np.full((height, width), np.inf, np.float32)
                best_index = np.zeros((height, width), np.int32)
                for index, color in enumerate(self.palette):
                    distance = np.sum((pixels - color) ** 2, axis=2)
                    closer = distance < best_distance
                    best_distance[closer] = distance[closer]
                    best_index[closer] = index
                relative = best_index.astype(np.float32) / (len(self.palette) - 1)
                matched = (best_distance <= self.distance ** 2) & valid
                quality["palette_match_fraction"] = float(matched.sum() / max(1, valid.sum()))
                mask[(relative >= self.threshold) & matched] = 255
                kernel = np.ones((self.kernel, self.kernel), np.uint8)
                mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
                mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
                mask[~matched] = 0
                count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
                filtered = np.zeros_like(mask)
                for index in range(1, count):
                    x, y, w, h, area = stats[index]
                    if area < self.area:
                        continue
                    component = labels == index
                    filtered[component] = 255
                    candidates.append(HotspotCandidate((int(x), int(y), int(x + w), int(y + h)), int(area), float(area / (height * width)), float(relative[component].mean()), float(relative[component].max())))
                mask = filtered
                limitations.append("Heat ordering is caller-supplied and not independently verified; display scaling and compression may change rankings")
            else:
                limitations.append("Palette heat ordering is unverified; hotspot candidates are withheld")
                quality["palette_match_fraction"] = None
            self._processed[frame.sensor_id] = stamp
            return ThermalEvidence("success", frame.sensor_id, stamp, tuple(candidates), quality, self.mode,
                                   self.provenance, tuple(limitations), (time.perf_counter() - start) * 1000, mask)
        except Exception as exc:
            return ThermalEvidence("error", error=f"{type(exc).__name__}: {exc}")
