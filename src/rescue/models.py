"""Rescue-event snapshots and evidence-gated spatial observations."""

from dataclasses import asdict, dataclass, field, replace
from enum import Enum
import json
import math

from src.fusion.missing import InformationKind


class EventKind(str, Enum):
    PERSON = "person"
    FIRE = "fire"
    SMOKE = "smoke"
    THERMAL_HAZARD = "thermal_hazard"
    DISTRESS = "distress"
    EXPLOSION = "explosion_like"
    HAZARDOUS_GAS = "hazardous_gas"
    TEMPERATURE_ALERT = "temperature_alert"


class SpatialMethod(str, Enum):
    SURVEY = "survey"
    RANGE_BEARING = "range_bearing"
    TRIANGULATION = "triangulation"
    SYNTHETIC_TRUTH = "synthetic_truth"


def _label(value):
    return isinstance(value, str) and bool(value.strip())


def _timestamp(value):
    return type(value) is int and value >= 0


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


@dataclass(frozen=True)
class MissionIdentity:
    mission_id: str
    clock_id: str
    synthetic: bool = False

    def __post_init__(self):
        if not _label(self.mission_id) or not _label(self.clock_id) or type(self.synthetic) is not bool:
            raise ValueError("Mission identity requires a mission ID, clock ID and explicit synthetic flag")


@dataclass(frozen=True)
class SpatialReference:
    mission: MissionIdentity
    coordinate_frame: str
    position_origin: str
    segment: int | None = None

    def __post_init__(self):
        if (not isinstance(self.mission, MissionIdentity)
                or not _label(self.coordinate_frame) or not _label(self.position_origin)
                or (self.segment is not None and not _timestamp(self.segment))):
            raise ValueError("Spatial reference requires a mission, frame and physical origin")

    @classmethod
    def from_navigation(cls, mission, decision):
        """Use navigation only to identify the frame and physical origin."""
        state = decision.state
        if (state.position_m is None or len(state.position_m) != 3 or not all(_finite(v) for v in state.position_m)
                or not _timestamp(state.timestamp_ns) or state.position_timestamp_ns != state.timestamp_ns
                or state.position_kind not in ("measurement", "measurement_derived", "corrected")
                or not _label(state.position_frame) or not _label(state.position_origin)
                or not _finite(state.position_uncertainty_m) or state.position_uncertainty_m < 0):
            return None
        return cls(mission, state.position_frame, state.position_origin, state.segment)


@dataclass(frozen=True)
class EventEvidence:
    evidence_id: str
    source_timestamp_ns: int
    sensor_id: str
    modality: str
    detector: str
    semantic: str
    measurement_id: str | None = None
    content_revision: str | None = None
    detection_id: str | None = None
    reliability: float | None = None
    model_score: float | None = None
    measurement: float | None = None
    units: str | None = None
    bbox_xyxy: tuple | None = None
    spatial_scope: str | None = None
    polarity: str | None = None
    measurement_status: str | None = None
    origin: str = "observed"
    cached: bool = False
    provenance: dict = field(default_factory=dict)
    reasons: tuple = ()


@dataclass(frozen=True)
class SpatialObservation:
    """An upstream association and 3D fix for the event target itself."""

    reference: SpatialReference
    measurement_id: str
    target_evidence_id: str
    target_timestamp_ns: int
    timestamp_ns: int
    position_m: tuple
    uncertainty_m: float
    method: SpatialMethod
    provenance: str


@dataclass(frozen=True)
class RescueEvent:
    event_id: str
    mission: MissionIdentity
    kind: EventKind
    semantic: str
    information_kind: InformationKind
    decision_timestamp_ns: int
    evidence: tuple[EventEvidence, ...] = ()
    support: float | None = None
    severity: str = "unknown"
    uncertainty: tuple = ()
    reasons: tuple = ()
    inference_method: str | None = None
    estimate: float | None = None
    estimate_units: str | None = None
    estimate_range: tuple | None = None
    estimate_confidence_weight: float | None = None
    provenance: dict = field(default_factory=dict)
    location: SpatialObservation | None = field(default=None, init=False)
    localization_reason: str = field(default="spatial_evidence_missing", init=False)

    def __post_init__(self):
        if (not isinstance(self.mission, MissionIdentity) or not isinstance(self.kind, EventKind)
                or not isinstance(self.information_kind, InformationKind) or not _label(self.event_id)
                or not _label(self.semantic) or not _timestamp(self.decision_timestamp_ns)):
            raise ValueError("Invalid rescue event identity or decision timestamp")

    def with_spatial_evidence(
        self, observation: SpatialObservation | None, reference: SpatialReference, *,
        max_age_ns: int = 1_000_000_000, max_sync_offset_ns: int = 0,
    ) -> "RescueEvent":
        """Return a snapshot incorporating only eligible evidence from this decision."""
        if not _timestamp(max_age_ns) or not _timestamp(max_sync_offset_ns):
            raise ValueError("Spatial timing limits must be nonnegative integer nanoseconds")
        reason = self._spatial_rejection(observation, reference, max_age_ns, max_sync_offset_ns)
        event = replace(self)
        object.__setattr__(event, "localization_reason", reason or "independent_spatial_evidence")
        if reason is None:
            object.__setattr__(event, "location", replace(
                observation, position_m=tuple(float(v) for v in observation.position_m)))
        return event

    def _spatial_rejection(self, observation, reference, max_age_ns, max_sync_offset_ns):
        if observation is None:
            return "spatial_evidence_missing"
        if self.information_kind is not InformationKind.OBSERVED:
            return "event_target_unobserved"
        if (not isinstance(observation, SpatialObservation) or not isinstance(reference, SpatialReference)
                or not isinstance(observation.reference, SpatialReference)):
            return "spatial_evidence_invalid"
        if self.mission != reference.mission or self.mission != observation.reference.mission:
            return "mission_or_clock_mismatch"
        if observation.reference != reference:
            return "frame_origin_or_segment_mismatch"
        if (not isinstance(observation.method, SpatialMethod)
                or (observation.method is SpatialMethod.SYNTHETIC_TRUTH and not self.mission.synthetic)
                or not _label(observation.measurement_id) or not _label(observation.provenance)
                or not isinstance(observation.position_m, (tuple, list)) or len(observation.position_m) != 3
                or not all(_finite(v) for v in observation.position_m)
                or not _finite(observation.uncertainty_m) or observation.uncertainty_m < 0):
            return "spatial_evidence_invalid"
        if (len(self.evidence) != 1 or observation.target_evidence_id != self.evidence[0].evidence_id
                or observation.target_timestamp_ns != self.evidence[0].source_timestamp_ns
                or self.evidence[0].origin != "observed" or self.evidence[0].polarity != "positive"
                or observation.measurement_id == observation.target_evidence_id):
            return "target_evidence_mismatch"
        if not all(_timestamp(stamp) and 0 <= self.decision_timestamp_ns - stamp <= max_age_ns
                   for stamp in (observation.timestamp_ns, observation.target_timestamp_ns)):
            return "spatial_evidence_stale_or_future"
        if abs(observation.timestamp_ns - observation.target_timestamp_ns) > max_sync_offset_ns:
            return "spatial_evidence_unsynchronized"
        return None

    def to_json(self):
        payload = asdict(self)
        payload["schema_version"] = 1
        payload["localization_status"] = "localized" if self.location is not None else "unlocalized"
        return json.dumps(payload, allow_nan=False)

    def to_dict(self):
        return json.loads(self.to_json())
