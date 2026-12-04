"""Shared observation contracts, independent of detector backends."""
from dataclasses import dataclass

@dataclass(frozen=True)
class ComponentResult:
    status: str
    source_timestamp_seconds: float | None = None
    processing_monotonic_seconds: float | None = None
    age_seconds: float | None = None
    evidence: object = None
    error: str | None = None
    audio_generation: int | None = None
    source_start_timestamp_seconds: float | None = None
    measurement_id: str | None = None
    content_revision: str | None = None


@dataclass(frozen=True)
class PerceptionObservation:
    timestamp_seconds: float
    mission: object
    components: dict
    health: object = None
    limitations: tuple = ('Playback alignment is estimated, not verified capture synchronization',
                          'Environmental and audio streams may be simulated',
                          'Missing evidence does not establish absence of a hazard')
    reliability: object = None
    stream_epochs: tuple = ()
    recovery: object = None
