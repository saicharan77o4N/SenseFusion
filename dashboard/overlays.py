"""Frame-bound detection projection for synchronized recorded JPEGs."""
from math import isfinite


def _overlap(first, second):
    x, y, right, bottom = first
    a, b, c, d = second
    intersection = max(0, min(right, c) - max(x, a)) * max(0, min(bottom, d) - max(y, b))
    return intersection / ((right - x) * (bottom - y) + (c - a) * (d - b) - intersection)


class IgniteRgbOverlays:
    """Display-only history of exact FireWatch matches, independent of JPEG publication."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.binding = None
        self.last_ns = -1
        self.samples = []

    def update(self, frame, groups, max_age_ns):
        binding = tuple(frame[key] for key in ('sensor_id', 'content_revision', 'original_width', 'original_height'))
        stamp = frame['source_timestamp_ns']
        if self.binding != binding or stamp < self.last_ns:
            self.clear()
            self.binding = binding
        if stamp > self.last_ns:
            self.last_ns = stamp
            # The native decoder can itself lag by one freshness window.
            self.samples = [row for row in self.samples if stamp - row['source_timestamp_ns'] <= 2 * max_age_ns]
            boxes = next((row['boxes'] for row in groups or ()
                          if row['model'] == 'fire' and row['state'] == 'observed'), ())
            smoothed = []
            for label in ('fire', 'smoke'):
                previous = next(([box for box in row['boxes'] if box['label'] == label]
                                 for row in reversed(self.samples)
                                 if stamp - row['source_timestamp_ns'] <= max_age_ns
                                 and any(box['label'] == label for box in row['boxes'])), [])
                for box in (box for box in boxes if box['label'] == label):
                    bounds = box['bounds']
                    match = max(previous, key=lambda old: _overlap(old['bounds'], bounds), default=None)
                    if match is not None and _overlap(match['bounds'], bounds) >= .5:
                        previous.remove(match)
                        bounds = tuple(.25 * old + .75 * new for old, new in zip(match['bounds'], bounds))
                    smoothed.append({**box, 'bounds': bounds})
            if smoothed:
                self.samples = [*self.samples[-11:], dict(source_timestamp_ns=stamp,
                                                        boxes=smoothed)]


def group_hotspots(boxes, *, gap=6, limit=8):
    """Merge adjacent display boxes, then keep the largest groups."""
    groups = []
    for box in boxes:
        a, b, c, d = box
        index = 0
        while index < len(groups):
            x, y, right, bottom = groups[index]
            if a <= right + gap and x <= c + gap and b <= bottom + gap and y <= d + gap:
                a, b, c, d = min(a, x), min(b, y), max(c, right), max(d, bottom)
                groups.pop(index)
                index = 0
            else:
                index += 1
        groups.append((a, b, c, d))
    return sorted(groups, key=lambda box: (box[2]-box[0])*(box[3]-box[1]), reverse=True)[:limit]


def frame_overlays(current, name, frame):
    observations = current.get("observations", ())
    observation = observations[-1] if observations else {}
    keys = ("sensor_id", "frame_index", "source_timestamp_seconds", "content_revision")
    recorded = observation.get("frames", {}).get(name) or {}
    components = observation.get("perception", {}) if all(
        recorded.get(key) == frame[key] for key in keys) else {}
    sensor = frame["sensor_id"]
    source = frame["source_timestamp_seconds"]
    measurement = f'{sensor}|{frame["frame_index"]}|{source}'
    aligned = frame["aligned_timestamp_ns"]
    result = []
    for model in ("person", "fire") if name == "rgb" else ("thermal",):
        component = components.get(model, {})
        stamp = component.get("source_timestamp_seconds")
        exact = (type(stamp) in (float, int) and isfinite(stamp)
                 and round(stamp * 1_000_000_000) == aligned
                 and component.get("measurement_id") == measurement
                 and component.get("content_revision") == frame["content_revision"])
        state = component.get("status")
        entry = {"model": model, "state": "unavailable", "boxes": []}
        result.append(entry)
        if state in ("skipped", "stale", "superseded"):
            entry["state"] = "stale" if state != "skipped" else "unavailable"
        ignite_thermal = model == "thermal" and component.get("method") == "ignite_tlinear_tiff"
        if not exact or (state != "success" and not (ignite_thermal and state == "repeated")):
            continue
        if model == "thermal":
            if component.get("evidence_sensor_id") != sensor or component.get("evidence_timestamp_seconds") != source:
                continue
            candidates = component.get("candidates")
        else:
            candidates = component.get("detections")
        if not isinstance(candidates, (tuple, list)):
            continue
        for candidate in candidates[:64]:
            if model != "thermal" and (candidate.get("sensor_id") != sensor
                                       or candidate.get("timestamp_seconds") != source):
                continue
            bounds = candidate.get("bbox_xyxy", ())
            label = ("Radiometric hotspot" if component.get("method") == "ignite_tlinear_tiff" else "Relative hotspot") if model == "thermal" else candidate.get("label")
            confidence = None if model == "thermal" else candidate.get("confidence")
            if (len(bounds) == 4 and all(type(x) in (int, float) and isfinite(x) for x in bounds)
                    and bounds[0] < bounds[2] and bounds[1] < bounds[3] and isinstance(label, str)
                    and (model == "thermal" or type(confidence) in (int, float) and 0 <= confidence <= 1)):
                entry["boxes"].append({"label": label[:80], "confidence": confidence, "bounds": bounds})
        if ignite_thermal:
            entry["boxes"] = [{"label": "Radiometric hotspot group", "confidence": None, "bounds": bounds}
                              for bounds in group_hotspots([box["bounds"] for box in entry["boxes"]])]
        if entry["boxes"] or not candidates:
            entry["state"] = "observed"
    return result
