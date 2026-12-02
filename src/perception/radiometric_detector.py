"""Exploratory segmentation of Celsius TIFF values with explicit quality masks."""
from dataclasses import dataclass
import json
import math
from pathlib import Path
import time
from typing import Optional

import cv2
import numpy as np

from src.acquisition.radiometric_sensor import RadiometricFrame


@dataclass(frozen=True)
class RadiometricHotspot:
    bbox_xyxy: tuple
    pixel_area: int
    image_coverage: float
    valid_mean_c: Optional[float]
    valid_max_c: Optional[float]
    observed_max_c: float
    saturated_pixels: int


@dataclass(frozen=True)
class RadiometricEvidence:
    status: str
    sensor_id: Optional[str] = None
    source_path: Optional[str] = None
    timestamp: Optional[str] = None
    provenance: str = ""
    units: str = "Celsius"
    threshold_c: Optional[float] = None
    candidates: tuple = ()
    valid_mask: Optional[np.ndarray] = None
    questionable_mask: Optional[np.ndarray] = None
    saturated_mask: Optional[np.ndarray] = None
    hotspot_mask: Optional[np.ndarray] = None
    quality: Optional[dict] = None
    limitations: tuple = ()
    latency_ms: Optional[float] = None
    error: Optional[str] = None


class RadiometricDetector:
    """Detect temperature regions for exploratory analysis, not fire classification."""

    def __init__(self, config_path=None, *, threshold_c=None):
        if config_path is None:
            config_path = Path(__file__).resolve().parents[2] / "config/radiometric_perception.json"
        cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
        self.threshold = cfg["threshold_c"] if threshold_c is None else threshold_c
        self.limit = cfg["approximate_saturation_c"]
        self.values = cfg["questionable_values_c"]
        self.atol = cfg["questionable_atol_c"]
        self.area, self.kernel = cfg["min_area_pixels"], cfg["morphology_kernel"]
        numbers = [self.threshold, self.limit, self.atol]
        if (not isinstance(self.values, list) or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in numbers + self.values)
                or self.atol < 0 or self.threshold > self.limit):
            raise ValueError("Invalid threshold, approximate limit or questionable values")
        if any(isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in (self.area, self.kernel)) or self.kernel % 2 != 1:
            raise ValueError("Minimum area and odd kernel must be positive integers")

    def process(self, frame):
        """Return masks and candidates. Above-range readings are not exact temperatures."""
        if frame is None:
            return RadiometricEvidence("unavailable")
        try:
            if not isinstance(frame, RadiometricFrame) or frame.units != "Celsius":
                raise ValueError("Expected a Celsius RadiometricFrame")
            a = frame.temperature_c
            if not isinstance(a, np.ndarray) or a.dtype != np.float32 or a.ndim != 2 or not a.size:
                raise ValueError("Expected a nonempty float32 temperature array")
            start = time.perf_counter()
            finite = np.isfinite(a)
            questionable = ~finite
            for value in self.values:
                questionable |= finite & np.isclose(a, value, rtol=0, atol=self.atol)
            saturated = finite & ~questionable & (a > self.limit)
            valid = finite & ~questionable & ~saturated
            eligible = valid | saturated
            mask = ((a >= self.threshold) & eligible).astype(np.uint8)
            kernel = np.ones((self.kernel, self.kernel), np.uint8)
            mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
            mask[~eligible] = 0
            count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
            result = np.zeros_like(mask)
            candidates = []
            h, w = a.shape
            for i in range(1, count):
                x, y, cw, ch, area = map(int, stats[i])
                if area < self.area:
                    continue
                region = labels == i
                values = a[region & valid]
                observed = a[region]
                result[region] = 255
                candidates.append(RadiometricHotspot((x, y, x + cw, y + ch), area, area / a.size,
                    float(values.mean()) if values.size else None, float(values.max()) if values.size else None,
                    float(observed.max()), int((region & saturated).sum())))
            quality = {"valid_pixels": int(valid.sum()), "questionable_pixels": int(questionable.sum()),
                       "nonfinite_pixels": int((~finite).sum()), "saturated_pixels": int(saturated.sum()),
                       "hotspot_coverage": float(np.count_nonzero(result) / a.size)}
            limits = ("Experimental threshold is not an operational safety limit",
                      "Candidates are not confirmed fires or survivors",
                      "Valid means not flagged by this policy, not independently calibrated",
                      "Repeated minima are heuristic flags, not confirmed invalid values",
                      "Above approximately 500 C, exact temperature is unreliable; saturation is not confirmed",
                      "Calibration, invalid-value convention and image registration are unverified")
            return RadiometricEvidence("success", frame.sensor_id, frame.source_path, frame.timestamp,
                frame.provenance, frame.units, float(self.threshold), tuple(candidates), valid, questionable,
                saturated, result, quality, limits, (time.perf_counter()-start)*1000)
        except Exception as exc:
            return RadiometricEvidence("error", error=f"{type(exc).__name__}: {exc}")
