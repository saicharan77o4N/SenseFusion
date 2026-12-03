"""Sequential video acquisition with estimated playback timestamps."""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union

import cv2
import numpy as np


@dataclass
class SensorFrame:
    """A decoded frame and its estimated position in the video."""

    sensor_id: str
    frame_index: int
    timestamp_seconds: float
    frame: np.ndarray
    content_revision: str = ""


class VideoSensor:
    """Read a video sequentially. Use as a context manager or call close().

    Timestamps are estimated playback times (frame index / FPS), not verified
    synchronized capture timestamps. Variable-frame-rate videos may differ.
    """

    def __init__(self, video_path: Union[str, Path], sensor_id: str) -> None:
        self.video_path = Path(video_path)
        self.sensor_id = sensor_id
        if not self.video_path.is_file():
            raise FileNotFoundError(f"Video file not found: {self.video_path}")

        self._capture = cv2.VideoCapture(str(self.video_path))
        if not self._capture.isOpened():
            self._capture.release()
            raise ValueError(f"Cannot open video: {self.video_path}")

        self.fps = float(self._capture.get(cv2.CAP_PROP_FPS))
        self.width = int(self._capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.height = int(self._capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        self.frame_count = int(self._capture.get(cv2.CAP_PROP_FRAME_COUNT))
        if not np.isfinite(self.fps) or self.fps <= 0:
            self._capture.release()
            raise ValueError(f"Video has invalid FPS: {self.video_path}")
        self.resolution = (self.width, self.height)
        self.duration_seconds = self.frame_count / self.fps
        self._frame_index = 0

    def read(self) -> Optional[SensorFrame]:
        """Return the next decoded frame, or None when no frame can be read."""
        if not self._capture.isOpened():
            return None
        success, frame = self._capture.read()
        if not success:
            return None
        index = self._frame_index
        self._frame_index += 1
        return SensorFrame(self.sensor_id, index, index / self.fps, frame)

    def close(self) -> None:
        """Release the video capture; safe to call more than once."""
        self._capture.release()

    def __enter__(self) -> "VideoSensor":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()
