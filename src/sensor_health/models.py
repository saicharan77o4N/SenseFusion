"""Typed, intentionally conservative sensor-health observations.

Health here describes observable stream and processing conditions, not whether a
sensor is physically sound or whether the scene contains a hazard.
"""
from dataclasses import dataclass
from enum import Enum
from typing import Mapping, Optional, Tuple


class HealthState(str, Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    STALE = "stale"
    UNAVAILABLE = "unavailable"
    INVALID = "invalid"
    FAILED = "failed"
    RECOVERING = "recovering"
    UNKNOWN = "unknown"


class HealthDomain(str, Enum):
    PHYSICAL_SENSOR = "physical_sensor"
    DATA_QUALITY = "data_quality"
    AI_DETECTOR = "ai_detector"


class HealthAspect(str, Enum):
    AVAILABILITY = "availability"
    FRESHNESS = "freshness"
    VALIDITY = "validity"
    SIGNAL_QUALITY = "signal_quality"
    TEMPORAL_STABILITY = "temporal_stability"
    EXECUTION = "execution"


@dataclass(frozen=True)
class SensorHealthObservation:
    """One independently assessed health aspect for a sensor or consumer."""
    sensor_id: str
    modality: str
    domain: HealthDomain
    aspect: HealthAspect
    state: HealthState
    timestamp_seconds: float
    measurement_timestamp_seconds: Optional[float]
    measurement_age_seconds: Optional[float]
    provenance: Mapping[str, str]
    reasons: Tuple[str, ...] = ()
    metrics: Mapping[str, float] = None


@dataclass(frozen=True)
class SensorHealthReport:
    timestamp_seconds: float
    observations: Tuple[SensorHealthObservation, ...]

