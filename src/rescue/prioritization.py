"""Explainable operator-attention ranking over rescue tracker snapshots."""

from dataclasses import asdict, dataclass, field

from .models import EventKind, InformationKind, _finite, _timestamp
from .tracking import TrackState


_TYPE_POINTS = {
    EventKind.PERSON.value: 38, EventKind.DISTRESS.value: 42, EventKind.FIRE.value: 25,
    EventKind.SMOKE.value: 14, EventKind.THERMAL_HAZARD.value: 20, EventKind.EXPLOSION.value: 26,
    EventKind.HAZARDOUS_GAS.value: 22, EventKind.TEMPERATURE_ALERT.value: 18,
}
_SEVERITY_POINTS = {"unknown": 0, "low": 10, "medium": 22, "warning": 22, "high": 32, "critical": 50}
_EVIDENCE_WEIGHTS = {"observed": 1., "inferred": .55, "unknown": .25}
_EVIDENCE_LABELS = {"observed": "detector_supported", "inferred": "inferred", "unknown": "unknown"}


@dataclass(frozen=True)
class PriorityConfig:
    type_points: dict = field(default_factory=lambda: dict(_TYPE_POINTS))
    severity_points: dict = field(default_factory=lambda: dict(_SEVERITY_POINTS))
    evidence_weights: dict = field(default_factory=lambda: dict(_EVIDENCE_WEIGHTS))
    freshness_window_ns: int = 5_000_000_000
    freshness_points: float = 10.
    reliability_points: float = 12.
    stale_high_severity_floor: float = 60.

    def __post_init__(self):
        for values, defaults in ((self.type_points, _TYPE_POINTS), (self.severity_points, _SEVERITY_POINTS),
                                 (self.evidence_weights, _EVIDENCE_WEIGHTS)):
            if set(values) != set(defaults) or not all(_finite(v) and v >= 0 for v in values.values()):
                raise ValueError("Priority weights must cover the existing categories and be finite and nonnegative")
        if not _timestamp(self.freshness_window_ns) or self.freshness_window_ns == 0:
            raise ValueError("Freshness window must be positive integer nanoseconds")
        if not all(_finite(v) and v >= 0 for v in (
            self.freshness_points, self.reliability_points, self.stale_high_severity_floor,
        )):
            raise ValueError("Priority point values must be finite and nonnegative")


def snapshot_tracks(snapshot):
    yield from snapshot["incidents"]
    for layer in snapshot["spatial_layers"]:
        yield from layer["hazards"]
        yield from layer["other_tracks"]


def prioritize_incidents(snapshot, now_ns, *, config=None, unknown_events=()):
    """Rank historical tracks and current Step 34A unknown conditions for display."""
    config = config if config is not None else PriorityConfig()
    snapshot_time = snapshot["timestamp_ns"]
    if not _timestamp(now_ns) or (snapshot_time is not None and not 0 <= snapshot_time <= now_ns):
        raise ValueError("Priority report requires a causal snapshot timestamp")

    incidents = []
    for track in snapshot_tracks(snapshot):
        event = track["observations"][-1]
        incidents.append(_prioritize(track, event, now_ns, config))
    # Unknown observations belong to the current Step 34A tick. They do not
    # create tracks or refresh an earlier detector-supported incident.
    seen = set()
    for event in unknown_events:
        if (event.information_kind is not InformationKind.UNKNOWN or event.decision_timestamp_ns != now_ns
                or asdict(event.mission) != snapshot["mission"]):
            raise ValueError("Unknown conditions must come from the report mission and current tick")
        if event.event_id in seen:
            continue
        seen.add(event.event_id)
        incidents.append(_prioritize(None, event.to_dict(), now_ns, config))
    incidents.sort(key=lambda row: (
        row["state"] == TrackState.RESOLVED.value, -row["priority_score"], row["incident_id"],
    ))
    return {
        "schema_version": 1, "mission": dict(snapshot["mission"]), "timestamp_ns": now_ns,
        "score_semantics": "heuristic_operator_attention", "incidents": incidents,
    }


def _prioritize(track, event, now_ns, config):
    last_seen = None if track is None else track["last_seen_ns"]
    state = "unknown" if track is None else track["state"]
    age = None if last_seen is None else now_ns - last_seen
    if age is not None and age < 0:
        raise ValueError("Track observation cannot follow the report time")
    if state == TrackState.ACTIVE.value and age >= config.freshness_window_ns:
        state = TrackState.STALE.value
    freshness = 0. if age is None or state != TrackState.ACTIVE.value else max(
        0., 1. - age / config.freshness_window_ns,
    )
    scores = [ev["reliability"] for ev in event["evidence"]
              if _finite(ev["reliability"]) and 0 <= ev["reliability"] <= 1]
    reliability = max(scores, default=None)
    information_kind = event["information_kind"]
    severity, kind = event["severity"], event["kind"]
    prior_criticality = (severity,) if track is None else (
        severity, *(entry["severity"] for entry in track["severity_history"])
    )
    stale_review = state == TrackState.STALE.value and any(
        level in ("high", "critical") for level in prior_criticality
    )
    components = {
        "event_type": config.type_points[kind], "severity": config.severity_points.get(severity, 0),
        "freshness": freshness * config.freshness_points, "reliability": (reliability or 0.) * config.reliability_points,
    }
    weight = config.evidence_weights[information_kind]
    score = sum(components.values()) * weight
    if stale_review:
        score = max(score, config.stale_high_severity_floor * weight)
    if state == TrackState.RESOLVED.value:
        score = 0.
    track_id = None if track is None else track["track_id"]
    return {
        "incident_id": event["event_id"] if track_id is None else f"track:{track_id}",
        "track_id": track_id, "kind": kind, "semantic": event["semantic"], "severity": severity,
        "state": state, "last_seen_ns": last_seen, "age_ns": age, "reliability": reliability,
        "information_kind": information_kind, "evidence_status": _EVIDENCE_LABELS[information_kind],
        "priority_score": score, "priority_components": components, "evidence_weight": weight,
        "stale_high_severity_attention": stale_review, "latest_event": event, "track": track,
    }
