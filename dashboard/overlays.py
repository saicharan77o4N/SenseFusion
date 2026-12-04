"""Frame-bound detection projection for synchronized recorded JPEGs."""
from math import isfinite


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
        if not exact or state != "success":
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
            label = "Relative hotspot" if model == "thermal" else candidate.get("label")
            confidence = None if model == "thermal" else candidate.get("confidence")
            if (len(bounds) == 4 and all(type(x) in (int, float) and isfinite(x) for x in bounds)
                    and bounds[0] < bounds[2] and bounds[1] < bounds[3] and isinstance(label, str)
                    and (model == "thermal" or type(confidence) in (int, float) and 0 <= confidence <= 1)):
                entry["boxes"].append({"label": label[:80], "confidence": confidence, "bounds": bounds})
        if entry["boxes"] or not candidates:
            entry["state"] = "observed"
    return result
