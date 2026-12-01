"""Estimate a thermal playback timestamp correction from video motion.

Adjusted thermal time = original thermal time + estimated offset. These are
playback timestamps, not verified capture times. Drift is flagged, not corrected.
"""

from dataclasses import asdict, dataclass, field
import json
import math
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

ALGORITHM_VERSION = 2
FEATURES = ("difference", "edges", "flow")


@dataclass
class SynchronizationResult:
    estimated_offset: Optional[float]
    correlation_score: Optional[float]
    peak_margin: Optional[float]
    overlap_duration: float
    reliable: bool
    reason: str
    sources: dict
    settings: dict
    windows: list = field(default_factory=list)
    feature_agreement: dict = field(default_factory=dict)
    possible_drift: bool = False
    drift_seconds_per_second: Optional[float] = None
    algorithm_version: int = ALGORITHM_VERSION

    def save(self, path: str) -> None:
        """Write this result and its pair identity to JSON."""
        Path(path).write_text(json.dumps(asdict(self), indent=2, allow_nan=False), encoding="utf-8")


def _identity(path: str) -> dict:
    source = Path(path).resolve(strict=True)
    stat = source.stat()
    return {"path": str(source), "size": stat.st_size, "modified_ns": stat.st_mtime_ns}


def load_result(path: str, rgb_path: str, thermal_path: str, settings: dict) -> SynchronizationResult:
    """Load a cached result only if both file identities and settings match."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("algorithm_version") != ALGORITHM_VERSION or data["sources"] != {"rgb": _identity(rgb_path), "thermal": _identity(thermal_path)} or data["settings"] != settings:
        raise ValueError("Cached result does not match the requested pair and settings")
    return SynchronizationResult(**data)


def _motion(path: str, rate: float, duration: float, size: tuple) -> tuple:
    capture = cv2.VideoCapture(str(path))
    try:
        if not capture.isOpened():
            raise ValueError(f"Cannot open video: {path}")
        fps = capture.get(cv2.CAP_PROP_FPS)
        if not math.isfinite(fps) or fps <= 0:
            raise ValueError(f"Invalid video FPS: {path}")
        times, values = [], {name: [] for name in FEATURES}
        previous = None
        previous_edges = None
        index = 0
        next_sample = 0.0
        while index / fps <= duration:
            ok, frame = capture.read()
            if not ok:
                break
            timestamp = index / fps
            index += 1
            if timestamp + 1e-9 < next_sample:
                continue
            gray = cv2.cvtColor(cv2.resize(frame, size), cv2.COLOR_BGR2GRAY)
            edges = cv2.Canny(gray, 50, 150)
            if previous is not None:
                times.append(timestamp)
                values["difference"].append(float(np.mean(cv2.absdiff(gray, previous))))
                values["edges"].append(float(np.mean(cv2.absdiff(edges, previous_edges))))
                flow = cv2.calcOpticalFlowFarneback(previous, gray, None, 0.5, 2, 15, 2, 5, 1.1, 0)
                values["flow"].append(float(np.mean(cv2.magnitude(flow[..., 0], flow[..., 1]))))
            previous = gray
            previous_edges = edges
            next_sample += 1.0 / rate
        return np.asarray(times), {name: np.asarray(signal) for name, signal in values.items()}
    finally:
        capture.release()


def estimate_signals(rgb_times, rgb_values, thermal_times, thermal_values, *,
                     sampling_rate: float, max_offset: float, min_overlap: float = 3.0) -> SynchronizationResult:
    """Estimate correction from sampled motion signals using normalized correlation."""
    if not all(math.isfinite(x) for x in (sampling_rate, max_offset, min_overlap)) or sampling_rate <= 0 or max_offset < 0 or min_overlap <= 0:
        raise ValueError("Invalid correlation settings")
    arrays = [np.asarray(x, dtype=float) for x in (rgb_times, rgb_values, thermal_times, thermal_values)]
    rt, rv, tt, tv = arrays
    empty = lambda reason: SynchronizationResult(None, None, None, 0.0, False, reason, {}, {})
    if any(a.ndim != 1 or not np.all(np.isfinite(a)) for a in arrays) or len(rt) != len(rv) or len(tt) != len(tv):
        raise ValueError("Signals must contain matching finite one-dimensional arrays")
    if len(rt) < 2 or len(tt) < 2:
        return empty("Insufficient motion samples")
    if np.any(np.diff(rt) <= 0) or np.any(np.diff(tt) <= 0):
        raise ValueError("Signal timestamps must increase strictly")
    if np.std(rv) < 1e-8 or np.std(tv) < 1e-8:
        return empty("Constant or uninformative motion signal")
    step = 1.0 / sampling_rate
    candidates = []
    for lag in range(-int(math.floor(max_offset * sampling_rate)), int(math.floor(max_offset * sampling_rate)) + 1):
        offset = lag * step
        start = max(rt[0], tt[0] + offset)
        end = min(rt[-1], tt[-1] + offset)
        count = int(math.floor((end - start) * sampling_rate + 1e-9)) + 1
        if count < 3 or (count - 1) * step + 1e-9 < min_overlap:
            continue
        grid = start + np.arange(count) * step
        a = np.interp(grid, rt, rv)
        b = np.interp(grid - offset, tt, tv)
        a = a - a.mean()
        b = b - b.mean()
        denom = np.linalg.norm(a) * np.linalg.norm(b)
        if denom > 1e-12:
            candidates.append((float(np.dot(a, b) / denom), offset, (count - 1) * step))
    if not candidates:
        return empty("Insufficient informative overlap")
    candidates.sort(reverse=True)
    score, offset, overlap = candidates[0]
    # Ignore the immediate neighborhood of the peak when assessing ambiguity.
    competitors = [c[0] for c in candidates[1:] if abs(c[1] - offset) >= max(0.5, 2 * step) - 1e-9]
    margin = score - max(competitors) if competitors else None
    reliable = score >= 0.4 and (margin is None or margin >= 0.05)
    reason = "Alignment peak passed heuristic checks" if reliable else ("Weak correlation" if score < 0.4 else "Ambiguous correlation peaks")
    return SynchronizationResult(offset, score, margin, overlap, reliable, reason, {}, {})


def estimate_features(rgb_times, rgb_features, thermal_times, thermal_features, *,
                      sampling_rate: float, analysis_duration: float, window_duration: float = 20.0,
                      max_offset: float = 5.0, min_overlap: float = 3.0) -> SynchronizationResult:
    """Estimate a consensus from feature signals in consecutive RGB time windows."""
    if not all(math.isfinite(x) for x in (sampling_rate, analysis_duration, window_duration, max_offset, min_overlap)) or sampling_rate <= 0 or analysis_duration <= 0 or window_duration <= 0 or max_offset < 0 or min_overlap <= 0:
        raise ValueError("Invalid analysis settings")
    rt, tt = np.asarray(rgb_times, dtype=float), np.asarray(thermal_times, dtype=float)
    if any(t.ndim != 1 or not np.all(np.isfinite(t)) or np.any(np.diff(t) <= 0) for t in (rt, tt)):
        raise ValueError("Signal timestamps must be finite and strictly increasing")
    for times, features in ((rt, rgb_features), (tt, thermal_features)):
        for values in features.values():
            array = np.asarray(values, dtype=float)
            if array.ndim != 1 or len(array) != len(times) or not np.all(np.isfinite(array)):
                raise ValueError("Feature arrays must match timestamps and be finite")
    agreement_tolerance = max(0.2, 2 / sampling_rate)
    windows = []
    for start in np.arange(0, analysis_duration, window_duration):
        end = min(float(start + window_duration), analysis_duration)
        rm = (rt >= start) & (rt < end)
        tm = (tt >= start - max_offset) & (tt < end + max_offset)
        diagnostics = {}
        for name in FEATURES:
            if name not in rgb_features or name not in thermal_features:
                diagnostics[name] = {"offset": None, "score": None, "peak_margin": None,
                                     "overlap_duration": 0.0, "reliable": False, "reason": "Feature unavailable"}
                continue
            result = estimate_signals(rt[rm], np.asarray(rgb_features[name])[rm], tt[tm],
                                      np.asarray(thermal_features[name])[tm], sampling_rate=sampling_rate,
                                      max_offset=max_offset, min_overlap=min_overlap)
            diagnostics[name] = {"offset": result.estimated_offset, "score": result.correlation_score,
                                 "peak_margin": result.peak_margin, "overlap_duration": result.overlap_duration,
                                 "reliable": result.reliable, "reason": result.reason}
        valid = [d for d in diagnostics.values() if d["reliable"]]
        offsets = [d["offset"] for d in valid]
        median = float(np.median(offsets)) if offsets else None
        inliers = [d for d in valid if abs(d["offset"] - median) <= agreement_tolerance + 1e-9]
        # Require two independent features, and a clear majority of valid estimates.
        good = len(inliers) >= 2 and len(inliers) / len(valid) >= 2 / 3
        windows.append({"start": float(start), "end": end,
                        "offset": float(np.median([d["offset"] for d in inliers])) if inliers else None,
                        "reliable": good, "feature_count": len(valid), "agreeing_features": len(inliers),
                        "features": diagnostics})
    good_windows = [w for w in windows if w["reliable"]]
    center = float(np.median([w["offset"] for w in good_windows])) if good_windows else None
    inlier_windows = [w for w in good_windows if abs(w["offset"] - center) <= agreement_tolerance + 1e-9]
    drift = False
    slope = None
    if len(good_windows) >= 3:
        x = np.array([(w["start"] + w["end"]) / 2 for w in good_windows])
        y = np.array([w["offset"] for w in good_windows])
        if np.ptp(y) >= max(0.3, 3 / sampling_rate):
            slope = float(np.polyfit(x, y, 1)[0])
            drift = bool(abs(np.corrcoef(x, y)[0, 1]) >= 0.8)
    enough = len(inlier_windows) >= (1 if len(windows) == 1 else 2)
    consistent = bool(good_windows) and len(inlier_windows) / len(good_windows) >= 2 / 3
    reliable = enough and consistent and not drift
    selected = [d for w in inlier_windows for d in w["features"].values()
                if d["reliable"] and abs(d["offset"] - w["offset"]) <= agreement_tolerance + 1e-9]
    reason = ("Possible temporal drift across windows" if drift else
              "Insufficient feature or window consensus" if not reliable else
              "Feature and window consensus passed heuristic checks")
    return SynchronizationResult(
        float(np.median([w["offset"] for w in inlier_windows])) if inlier_windows else None,
        float(np.median([d["score"] for d in selected])) if selected else None,
        float(np.median([d["peak_margin"] for d in selected if d["peak_margin"] is not None]))
        if any(d["peak_margin"] is not None for d in selected) else None,
        float(sum(min(d["overlap_duration"] for d in w["features"].values()
                      if d["reliable"] and abs(d["offset"] - w["offset"]) <= agreement_tolerance + 1e-9)
                  for w in inlier_windows)), reliable, reason, {}, {}, windows,
        {"reliable_windows": len(good_windows), "consensus_windows": len(inlier_windows),
         "total_windows": len(windows), "tolerance_seconds": agreement_tolerance}, drift, slope)


def estimate_offset(rgb_path: str, thermal_path: str, *, sampling_rate: float = 5.0,
                    analysis_duration: float = 30.0, max_offset: float = 5.0,
                    min_overlap: float = 3.0, resize: tuple = (64, 48),
                    window_duration: float = 20.0) -> SynchronizationResult:
    """Estimate the thermal correction independently for a pair of videos."""
    if not all(math.isfinite(x) for x in (sampling_rate, analysis_duration, max_offset, min_overlap, window_duration)) or sampling_rate <= 0 or analysis_duration <= 0 or max_offset < 0 or min_overlap <= 0 or window_duration <= 0:
        raise ValueError("Invalid analysis settings")
    if len(resize) != 2 or any(not isinstance(x, int) or x <= 0 for x in resize):
        raise ValueError("Resize dimensions must be positive integers")
    sources = {"rgb": _identity(rgb_path), "thermal": _identity(thermal_path)}
    settings = {"sampling_rate": sampling_rate, "analysis_duration": analysis_duration,
                "max_offset": max_offset, "min_overlap": min_overlap, "resize": list(resize),
                "window_duration": window_duration}
    rt, rv = _motion(rgb_path, sampling_rate, analysis_duration, resize)
    tt, tv = _motion(thermal_path, sampling_rate, analysis_duration, resize)
    result = estimate_features(rt, rv, tt, tv, sampling_rate=sampling_rate, analysis_duration=analysis_duration,
                               window_duration=window_duration, max_offset=max_offset, min_overlap=min_overlap)
    result.sources, result.settings = sources, settings
    return result
