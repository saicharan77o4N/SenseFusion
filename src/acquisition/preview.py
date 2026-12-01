"""Interactive, unverified playback-alignment preview.

Run from the project root with ``python -m src.acquisition.preview``.
"""

import argparse
import math
import time
from typing import Optional, Tuple

import cv2
import numpy as np

from .pipeline import AcquisitionPipeline
from .replay_engine import MultimodalObservation
from .video_sensor import SensorFrame

WINDOW_NAME = "SenseFusion acquisition preview"


def fit_frame(frame: np.ndarray, size: Tuple[int, int]) -> np.ndarray:
    """Fit a BGR or grayscale frame into (width, height), with black padding."""
    width, height = size
    if width <= 0 or height <= 0 or frame.size == 0:
        raise ValueError("Frame and output dimensions must be non-empty")
    if frame.ndim == 2:
        frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
    source_height, source_width = frame.shape[:2]
    scale = min(width / source_width, height / source_height)
    new_width = max(1, min(width, round(source_width * scale)))
    new_height = max(1, min(height, round(source_height * scale)))
    resized = cv2.resize(frame, (new_width, new_height), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
    canvas = np.zeros((height, width, 3), dtype=np.uint8)
    x, y = (width - new_width) // 2, (height - new_height) // 2
    canvas[y:y + new_height, x:x + new_width] = resized
    return canvas


def _text(image: np.ndarray, text: str, x: int, y: int, scale: float = 0.48) -> None:
    cv2.putText(image, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, (235, 235, 235), 1, cv2.LINE_AA)


def render_panel(sensor_name: str, sensor_frame: Optional[SensorFrame], offset: float,
                 size: Tuple[int, int] = (640, 360)) -> np.ndarray:
    """Render one observation's frame and metadata, without retaining frames."""
    width, height = size
    panel = np.zeros((height + 75, width, 3), dtype=np.uint8)
    _text(panel, sensor_name.upper(), 10, 20, 0.6)
    if sensor_frame is None:
        _text(panel, "Frame unavailable", 10, 47)
    else:
        _text(panel, f"Frame: {sensor_frame.frame_index}", 10, 43)
        _text(panel, f"Original: {sensor_frame.timestamp_seconds:.3f}s   Adjusted: {sensor_frame.timestamp_seconds + offset:.3f}s", 10, 65)
        panel[75:] = fit_frame(sensor_frame.frame, size)
    return panel


def compose_observation(observation: MultimodalObservation, *, thermal_offset: float,
                        mode: str, status: str, cache_hit: bool, speed: float,
                        panel_size: Tuple[int, int] = (640, 360)) -> np.ndarray:
    """Compose a display image without invoking any GUI functions."""
    rgb = render_panel("RGB", observation.frames.get("rgb"), 0.0, panel_size)
    thermal = render_panel("Thermal", observation.frames.get("thermal"), thermal_offset, panel_size)
    panels = np.concatenate((rgb, thermal), axis=1)
    footer = np.zeros((86, panels.shape[1], 3), dtype=np.uint8)
    _text(footer, f"Observation: {observation.timestamp_seconds:.3f}s   Thermal offset: {thermal_offset:+.3f}s   Speed: {speed:g}x", 10, 20)
    _text(footer, f"Mode: {mode}   Status: {status}   Cache hit: {'yes' if cache_hit else 'no'}", 10, 42)
    _text(footer, "Playback alignment only - capture synchronization and drift unverified", 10, 64)
    return np.concatenate((panels, footer), axis=0)


def run_preview(pipeline: AcquisitionPipeline, speed: float) -> None:
    """Display observations with responsive, pause-aware monotonic pacing.

    The caller must create the pipeline with real_time=False and owns it.
    """
    if not math.isfinite(speed) or speed <= 0:
        raise ValueError("Playback speed must be finite and positive")
    created = False
    try:
        cv2.namedWindow(WINDOW_NAME, cv2.WINDOW_NORMAL)
        created = True
        current = pipeline.read()
        if current is None:
            return
        pending = None
        paused = False
        wall_anchor, media_anchor = time.monotonic(), current.timestamp_seconds

        def display(observation: MultimodalObservation) -> None:
            image = compose_observation(observation, thermal_offset=pipeline.applied_offset,
                                        mode=pipeline.synchronization_mode,
                                        status=pipeline.synchronization_status,
                                        cache_hit=pipeline.cache_hit, speed=speed)
            cv2.imshow(WINDOW_NAME, image)

        display(current)
        while True:
            key = cv2.waitKey(10) & 0xFF
            if key in (ord("q"), ord("Q"), 27):
                break
            if cv2.getWindowProperty(WINDOW_NAME, cv2.WND_PROP_VISIBLE) < 1:
                break
            if key == ord(" "):
                paused = not paused
                if not paused:
                    # Reanchor after pause or single-step so paused time is never debt.
                    wall_anchor, media_anchor = time.monotonic(), current.timestamp_seconds
            if paused:
                if key in (ord("n"), ord("N")):
                    current = pending if pending is not None else pipeline.read()
                    pending = None
                    if current is None:
                        break
                    display(current)
                continue
            if pending is None:
                pending = pipeline.read()
                if pending is None:
                    break
            target = wall_anchor + (pending.timestamp_seconds - media_anchor) / speed
            if time.monotonic() >= target:
                current, pending = pending, None
                display(current)
    finally:
        if created:
            cv2.destroyWindow(WINDOW_NAME)


def main() -> None:
    parser = argparse.ArgumentParser(description="Preview estimated RGB and thermal playback alignment")
    parser.add_argument("--rgb", default="data/rgb/fire_scene_01.mp4")
    parser.add_argument("--thermal", default="data/thermal/fire_scene_01.mp4")
    parser.add_argument("--mode", choices=("automatic", "manual", "disabled"), default="automatic")
    parser.add_argument("--offset", type=float, default=0.0, help="Manual thermal correction in seconds")
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--tolerance", type=float, default=0.02)
    args = parser.parse_args()
    with AcquisitionPipeline(args.rgb, args.thermal, synchronization_mode=args.mode,
                             manual_offset=args.offset, tolerance=args.tolerance,
                             playback_speed=args.speed, real_time=False) as pipeline:
        run_preview(pipeline, args.speed)


if __name__ == "__main__":
    main()
