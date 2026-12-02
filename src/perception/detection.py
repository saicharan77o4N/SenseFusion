"""Structured object detections and inference outcomes."""

from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass(frozen=True)
class Detection:
    class_id: int
    label: str
    confidence: float
    bbox_xyxy: Tuple[float, float, float, float]
    sensor_id: str
    timestamp_seconds: float
    model_provenance: dict


@dataclass(frozen=True)
class DetectionResult:
    status: str  # success, skipped, unavailable, error
    detections: Tuple[Detection, ...] = ()
    latency_ms: Optional[float] = None
    gpu_allocated_bytes: Optional[int] = None
    gpu_peak_allocated_bytes: Optional[int] = None
    error: Optional[str] = None
