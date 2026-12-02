"""Load individual radiometric images without reducing their precision."""
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import cv2
import numpy as np


@dataclass(frozen=True)
class RadiometricFrame:
    """An image with source-provided units and unaltered capture-time text."""
    sensor_id: str
    source_path: str
    temperature_c: np.ndarray
    timestamp: Optional[str]
    provenance: str
    units: str = "Celsius"


def read_radiometric_tiff(path, sensor_id, provenance, timestamp=None):
    """Read a single-channel float32 Celsius TIFF; no calibration is implied."""
    if not isinstance(sensor_id, str) or not sensor_id.strip():
        raise ValueError("A sensor identity is required")
    if not isinstance(provenance, str) or not provenance.strip():
        raise ValueError("Source provenance is required")
    if timestamp is not None and not isinstance(timestamp, str):
        raise ValueError("Timestamp must be source text or None")
    path = Path(path)
    if path.suffix.lower() not in (".tif", ".tiff"):
        raise ValueError("Expected a TIFF file")
    data = path.read_bytes()
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None or image.ndim != 2 or image.dtype != np.float32 or not image.size:
        raise ValueError(f"Expected single-channel float32 radiometric TIFF: {path}")
    return RadiometricFrame(sensor_id, str(path), image, timestamp, provenance)
