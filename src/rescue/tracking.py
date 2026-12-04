"""Bounded tracking and frame-separated map snapshots for rescue observations."""

from collections import OrderedDict, deque
from dataclasses import asdict, dataclass
from enum import Enum
import json
import math

from .models import EventKind, InformationKind, MissionIdentity, RescueEvent, _finite, _label, _timestamp


class TrackState(str, Enum):
    ACTIVE = "active"
    STALE = "stale"
    RESOLVED = "resolved"


@dataclass(frozen=True)
class TrackingConfig:
    max_tracks: int = 256
    history_capacity: int = 16
    dedup_capacity: int = 4096
    max_observation_age_ns: int = 2_000_000_000
    association_window_ns: int = 3_000_000_000
    stale_after_ns: int = 5_000_000_000
    spatial_distance_m: float = 1.5
    max_spatial_uncertainty_m: float = 2.
    image_iou: float = .3
    duplicate_image_iou: float = .9

    def __post_init__(self):
        for name in ("max_tracks", "history_capacity", "dedup_capacity", "max_observation_age_ns",
                     "association_window_ns", "stale_after_ns"):
            value = getattr(self, name)
            if not _timestamp(value) or value == 0:
                raise ValueError(f"{name} must be a positive integer")
        for name in ("spatial_distance_m", "max_spatial_uncertainty_m"):
            value = getattr(self, name)
            if not _finite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        if (not _finite(self.image_iou) or not _finite(self.duplicate_image_iou)
                or not 0 < self.image_iou <= self.duplicate_image_iou <= 1):
            raise ValueError("Image overlap thresholds must be ordered within (0, 1]")


_HAZARDS = frozenset({
    EventKind.FIRE, EventKind.SMOKE, EventKind.THERMAL_HAZARD, EventKind.EXPLOSION,
    EventKind.HAZARDOUS_GAS, EventKind.TEMPERATURE_ALERT,
})
_SOURCE_EPISODES = frozenset({
    EventKind.DISTRESS, EventKind.EXPLOSION, EventKind.THERMAL_HAZARD,
    EventKind.HAZARDOUS_GAS, EventKind.TEMPERATURE_ALERT,
})


def _source(evidence):
    return evidence.sensor_id, evidence.modality


def _event_key(event):
    return event.kind, event.semantic, event.information_kind, event.inference_method


def _reference(event):
    return event.location.reference if event.location is not None else None


def _image_overlap(a, b):
    if a is None or b is None:
        return 0.
    left, top = max(a[0], b[0]), max(a[1], b[1])
    right, bottom = min(a[2], b[2]), min(a[3], b[3])
    intersection = max(0., right - left) * max(0., bottom - top)
    if intersection == 0:
        return 0.
    area = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1])
    return intersection / (area - intersection)


def _dedup_keys(event):
    # Scope a shared physical input to its interpretation. For example, one
    # audio window can support observed distress and inferred human presence.
    scope = _event_key(event)
    yield scope, "event", event.event_id
    for evidence in event.evidence:
        yield scope, "evidence", evidence.evidence_id
        if evidence.measurement_id:
            detection = evidence.detection_id
            if evidence.bbox_xyxy is not None:
                detection = tuple(evidence.bbox_xyxy)
            elif event.kind in _SOURCE_EPISODES:
                detection = None
            yield (scope, "measurement", _source(evidence), evidence.measurement_id,
                   evidence.source_timestamp_ns, detection)


def _same_capture(event, previous, duplicate_iou):
    for current in event.evidence:
        for old in previous.evidence:
            if _source(current) != _source(old) or current.source_timestamp_ns != old.source_timestamp_ns:
                continue
            if _image_overlap(current.bbox_xyxy, old.bbox_xyxy) >= duplicate_iou:
                return True
            if event.kind in _SOURCE_EPISODES and current.bbox_xyxy is None and old.bbox_xyxy is None:
                return True
    return False


@dataclass
class _Track:
    track_id: int
    first_seen_ns: int
    last_seen_ns: int
    history: deque
    observation_count: int = 0
    resolved_at_ns: int | None = None
    resolution_provenance: str | None = None

    @property
    def latest(self):
        return self.history[-1][1]

    def state(self, now_ns, stale_after_ns):
        if self.resolved_at_ns is not None:
            return TrackState.RESOLVED
        if now_ns - self.last_seen_ns >= stale_after_ns:
            return TrackState.STALE
        return TrackState.ACTIVE

    def add(self, stamp, event):
        self.last_seen_ns = stamp
        self.observation_count += 1
        self.history.append((stamp, event))


class RescueTracker:
    """Track one mission clock. Call update with an empty batch during gaps."""

    def __init__(self, mission: MissionIdentity, config: TrackingConfig | None = None):
        if not isinstance(mission, MissionIdentity):
            raise TypeError("A tracker requires a mission identity")
        self.mission = mission
        self.config = config if config is not None else TrackingConfig()
        self._tracks: dict[int, _Track] = {}
        self._seen = OrderedDict()
        self._now_ns = None
        self._next_id = 1
        self._evicted_tracks = 0

    def _check_time(self, now_ns):
        if not _timestamp(now_ns) or (self._now_ns is not None and now_ns < self._now_ns):
            raise ValueError("Tracker timestamps must be causal integer nanoseconds")

    def update(self, now_ns: int, events=()):
        """Consume one causal batch. Unknown observations age tracks without refreshing them."""
        self._check_time(now_ns)
        batch = tuple(events)
        for event in batch:
            if not isinstance(event, RescueEvent):
                raise TypeError("Expected RescueEvent observations")
            if event.mission != self.mission:
                raise ValueError("Event mission or clock does not match tracker")
            if event.decision_timestamp_ns > now_ns or any(
                not _timestamp(e.source_timestamp_ns) or e.source_timestamp_ns > event.decision_timestamp_ns
                for e in event.evidence
            ):
                raise ValueError("Event and evidence must precede or match the update time")
        self._now_ns = now_ns
        candidates = []
        for event in batch:
            if (event.information_kind is InformationKind.UNKNOWN or not event.evidence
                    or all(e.cached for e in event.evidence)):
                continue
            stamp = max(e.source_timestamp_ns for e in event.evidence if not e.cached)
            if now_ns - stamp <= self.config.max_observation_age_ns:
                candidates.append((stamp, event))
        # At equal times use the stronger spatial evidence first for duplicate
        # input. Remaining ties are stable across reordering of the batch.
        candidates.sort(key=lambda pair: (
            pair[0], pair[1].location is None, pair[1].event_id))
        for stamp, event in candidates:
            self._observe(stamp, event)

    def _match_score(self, event, previous):
        if _event_key(event) != _event_key(previous) or _reference(event) != _reference(previous):
            return None
        pairs = [(a, b) for a in event.evidence for b in previous.evidence if _source(a) == _source(b)]
        if not pairs:
            return None
        if event.location is not None:
            a, b = event.location, previous.location
            if max(a.uncertainty_m, b.uncertainty_m) > self.config.max_spatial_uncertainty_m:
                return None
            distance = math.dist(a.position_m, b.position_m)
            return distance if distance <= self.config.spatial_distance_m else None
        overlap = max(_image_overlap(a.bbox_xyxy, b.bbox_xyxy) for a, b in pairs)
        if overlap >= self.config.image_iou:
            return 1. - overlap
        if (event.kind in _SOURCE_EPISODES or event.information_kind is InformationKind.INFERRED) and all(
            a.bbox_xyxy is None and b.bbox_xyxy is None for a, b in pairs
        ):
            return 1.
        return None

    def _observe(self, stamp, event):
        keys = tuple(_dedup_keys(event))
        seen_ids = {self._seen[key] for key in keys if key in self._seen}
        if seen_ids:
            if len(seen_ids) == 1 and event.location is not None:
                track = self._tracks.get(next(iter(seen_ids)))
                if (track is not None and track.resolved_at_ns is None and track.latest.location is None
                        and track.latest.event_id == event.event_id and track.last_seen_ns == stamp
                        and any(e.evidence_id == event.location.target_evidence_id for e in track.latest.evidence)):
                    track.history[-1] = (stamp, event)
            return
        matches = []
        older_related_observation = False
        for track in self._tracks.values():
            if abs(stamp - track.last_seen_ns) > self.config.association_window_ns:
                continue
            score = self._match_score(event, track.latest)
            if score is None:
                continue
            if track.resolved_at_ns is not None:
                if stamp <= track.resolved_at_ns:
                    return
                continue
            if stamp < track.last_seen_ns:
                older_related_observation = True
                continue
            if stamp == track.last_seen_ns:
                if _same_capture(event, track.latest, self.config.duplicate_image_iou):
                    return
                continue
            matches.append((score, -track.last_seen_ns, track.track_id))
        if matches:
            track = self._tracks[min(matches)[2]]
        else:
            if older_related_observation:
                return
            if len(self._tracks) >= self.config.max_tracks:
                self._evict()
            track = _Track(self._next_id, stamp, stamp, deque(maxlen=self.config.history_capacity))
            self._tracks[track.track_id] = track
            self._next_id += 1
        track.add(stamp, event)
        for key in keys:
            self._seen[key] = track.track_id
            if len(self._seen) > self.config.dedup_capacity:
                self._seen.popitem(last=False)

    def _evict(self):
        # Prefer closed or stale records before current observations.
        priority = {TrackState.RESOLVED: 0, TrackState.STALE: 1, TrackState.ACTIVE: 2}
        track = min(self._tracks.values(), key=lambda t: (
            priority[t.state(self._now_ns, self.config.stale_after_ns)], t.last_seen_ns, t.track_id))
        del self._tracks[track.track_id]
        self._evicted_tracks += 1

    def resolve(self, track_id: int, now_ns: int, *, provenance: str):
        """Record explicit confirmation supplied by a caller with independent evidence."""
        self._check_time(now_ns)
        if not _label(provenance):
            raise ValueError("Resolution requires explicit provenance")
        track = self._tracks[track_id]
        self._now_ns = now_ns
        if track.resolved_at_ns is not None:
            return
        track.resolved_at_ns = now_ns
        track.resolution_provenance = provenance

    def summary(self) -> dict:
        """Count retained incident tracks without copying their histories."""
        states = {state.value: 0 for state in TrackState}
        for track in self._tracks.values():
            states[track.state(self._now_ns, self.config.stale_after_ns).value] += 1
        return {"tracks_by_state": states, "evicted_tracks": self._evicted_tracks}

    def snapshot(self) -> dict:
        """Return JSON-compatible spatial layers and a separate unlocalized incident feed."""
        layers = {}
        incidents = []
        for track in self._tracks.values():
            latest = track.latest
            record = {
                "track_id": track.track_id, "kind": latest.kind.value, "semantic": latest.semantic,
                "information_kind": latest.information_kind.value,
                "state": track.state(self._now_ns, self.config.stale_after_ns).value,
                "first_seen_ns": track.first_seen_ns, "last_seen_ns": track.last_seen_ns,
                "observation_count": track.observation_count, "severity": latest.severity,
                "severity_history": [{"timestamp_ns": stamp, "severity": event.severity}
                                     for stamp, event in track.history],
                "observations": [event.to_dict() for _, event in track.history],
                "resolved_at_ns": track.resolved_at_ns, "resolution_provenance": track.resolution_provenance,
            }
            reference = _reference(latest)
            if reference is None:
                incidents.append(record)
                continue
            layer = layers.setdefault(reference, {"reference": asdict(reference), "hazards": [], "other_tracks": []})
            layer["hazards" if latest.kind in _HAZARDS else "other_tracks"].append(record)
        return {
            "schema_version": 1, "mission": asdict(self.mission), "timestamp_ns": self._now_ns,
            "evicted_tracks": self._evicted_tracks, "spatial_layers": list(layers.values()), "incidents": incidents,
        }

    def to_json(self) -> str:
        return json.dumps(self.snapshot(), allow_nan=False)
