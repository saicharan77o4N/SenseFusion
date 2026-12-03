"""Evidence and assessment contracts; scores are not probabilities."""
from dataclasses import dataclass
from enum import Enum
from typing import Mapping, Optional, Tuple


class EvidencePolarity(str, Enum):
    POSITIVE = 'positive'
    NEGATIVE = 'negative'
    UNAVAILABLE = 'unavailable'


@dataclass(frozen=True)
class Evidence:
    task: str
    sensor_id: str
    modality: str
    detector: str
    source_timestamp_seconds: float
    model_score: Optional[float]
    polarity: EvidencePolarity
    measurement_id: str
    content_revision: str = ''
    semantic: str = ''
    spatial_scope: Optional[str] = None
    model_provenance: Optional[Mapping] = None
    sensor_provenance: Optional[Mapping] = None
    measurement: Optional[float] = None
    units: Optional[str] = None
    reasons: Tuple[str, ...] = ()
    detection_id: str = ''
    bbox_xyxy: Optional[Tuple[float, float, float, float]] = None
    measurement_status: Optional[str] = None
    measurement_age_seconds: Optional[float] = None
    origin: str = 'observed'


@dataclass(frozen=True)
class EvidenceContribution:
    evidence: Evidence
    age_seconds: float
    freshness: float
    sensor_reliability: Optional[float]
    detector_execution: Optional[float]
    detector_status: str
    eligible: bool
    cached: bool
    weight: float
    reasons: Tuple[str, ...]


@dataclass(frozen=True)
class FusedAssessment:
    task: str
    support: Optional[float]
    coverage: float
    uncertainty: Tuple[str, ...]
    disagreement: Tuple[str, ...]
    contributions: Tuple[EvidenceContribution, ...]
    measurements: Tuple[Evidence, ...]
    reasons: Tuple[str, ...]
    historical_measurements: Tuple[Evidence, ...] = ()


@dataclass(frozen=True)
class FusionReport:
    timestamp_seconds: float
    assessments: Tuple[FusedAssessment, ...]
    limitations: Tuple[str, ...] = ('Provisional evidence support, not calibrated probability',
                                    'No missing-sensor inference or verified cross-modal spatial registration')


@dataclass(frozen=True)
class FusedObservation:
    perception: object
    fusion: FusionReport
