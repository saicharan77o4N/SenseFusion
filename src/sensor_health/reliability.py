"""Provisional, stateless trust weights derived from health observations."""
from dataclasses import dataclass
from enum import Enum
import json
import math
from pathlib import Path
from typing import Mapping, Optional, Tuple

from .models import HealthAspect, HealthDomain, HealthState


class Eligibility(str, Enum):
    ELIGIBLE = 'eligible'
    INELIGIBLE = 'ineligible'
    UNKNOWN = 'unknown'


@dataclass(frozen=True)
class ReliabilityFactor:
    aspect: HealthAspect
    state: HealthState
    weight: float
    reasons: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ReliabilityObservation:
    sensor_id: str
    modality: str
    timestamp_seconds: float
    domain: HealthDomain
    score: Optional[float]
    eligibility: Eligibility
    factors: Tuple[ReliabilityFactor, ...]
    reasons: Tuple[str, ...]
    provenance: Mapping[str, str]
    metric: Optional[str] = None


@dataclass(frozen=True)
class ReliabilityReport:
    timestamp_seconds: float
    observations: Tuple[ReliabilityObservation, ...]
    reasons: Tuple[str, ...] = ()


class ReliabilityScorer:
    """Compute current engineering weights, not probabilities or fusion weights.

    State is deliberately not accumulated: recovery is immediately eligible when
    the health gates permit it; sustained ramp-up belongs to a later step.
    """
    def __init__(self, weights):
        expected = {'rgb', 'thermal', 'audio', 'gas', 'temperature'}
        if set(weights) != expected:
            raise ValueError('Reliability weights must cover all mission modalities')
        self.weights = {}
        for modality, values in weights.items():
            if set(values) != {'quality', 'stability'}:
                raise ValueError('Expected quality and stability weights')
            q, s = values['quality'], values['stability']
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1 for v in (q, s)) or q + s > 1:
                raise ValueError('Reliability weights must be finite, nonnegative and sum to at most one')
            self.weights[modality] = {'quality': float(q), 'stability': float(s)}

    @classmethod
    def from_file(cls, path=None):
        path = Path(path) if path else Path(__file__).resolve().parents[2] / 'config/sensor_reliability.json'
        cfg = json.loads(path.read_text(encoding='utf-8'))
        if cfg.get('schema_version') != 1 or set(cfg) != {'schema_version', 'description', 'weights'} or not isinstance(cfg['description'], str):
            raise ValueError('Invalid reliability configuration')
        return cls(cfg['weights'])

    def assess(self, report, timestamp_seconds=None):
        now = timestamp_seconds if timestamp_seconds is not None else getattr(report, 'timestamp_seconds', None)
        if not isinstance(now, (int, float)) or isinstance(now, bool) or not math.isfinite(now):
            raise ValueError('Reliability timestamp must be finite')
        if report is None:
            return ReliabilityReport(now, (), ('health_report_unavailable',))
        groups = {}
        for obs in report.observations:
            if obs.timestamp_seconds != now:
                continue
            key = (obs.sensor_id, obs.modality, obs.domain == HealthDomain.AI_DETECTOR)
            groups.setdefault(key, []).append(obs)
        output = []
        for (sensor_id, modality, detector), items in groups.items():
            aspects = {item.aspect: item for item in items}
            provenance = dict(next((i.provenance for i in items if i.provenance), {}))
            if detector:
                item = aspects.get(HealthAspect.EXECUTION)
                state = item.state if item else HealthState.UNKNOWN
                score = 1.0 if state in (HealthState.HEALTHY, HealthState.RECOVERING) else (0.0 if state in (HealthState.FAILED, HealthState.INVALID, HealthState.UNAVAILABLE, HealthState.STALE) else None)
                eligibility = Eligibility.UNKNOWN if score is None else (Eligibility.ELIGIBLE if score else Eligibility.INELIGIBLE)
                factors = (ReliabilityFactor(HealthAspect.EXECUTION, state, 0.0, item.reasons if item else ('missing_execution',)),)
                output.append(ReliabilityObservation(sensor_id, modality, now, HealthDomain.AI_DETECTOR, score, eligibility, factors,
                    tuple(item.reasons if item else ('missing_execution',)), provenance))
                continue
            # Sensor availability/freshness and data validity are separate domains.
            if modality not in self.weights:
                continue
            validity = aspects.get(HealthAspect.VALIDITY)
            output.append(self._score(sensor_id, modality, now, aspects, provenance))
            if modality == 'gas':
                for metric in ('co_ppm', 'h2s_ppm', 'oxygen_percent'):
                    flag = (validity.metrics or {}).get(metric + '_valid') if validity else None
                    output.append(self._score(sensor_id, modality, now, aspects, provenance, metric, flag))
        return ReliabilityReport(now, tuple(output), () if output else ('health_observations_unavailable',))

    def _score(self, sensor_id, modality, now, aspects, provenance, metric=None, metric_valid=None):
        gate_aspects = (HealthAspect.AVAILABILITY, HealthAspect.FRESHNESS, HealthAspect.VALIDITY)
        factors = []
        for aspect in (*gate_aspects, HealthAspect.SIGNAL_QUALITY, HealthAspect.TEMPORAL_STABILITY):
            item = aspects.get(aspect)
            state = item.state if item else HealthState.UNKNOWN
            reasons = item.reasons if item else ('assessment_missing',)
            if (metric is not None and aspect is HealthAspect.VALIDITY and item and metric_valid in (0, 1)
                    and item.state in (HealthState.HEALTHY, HealthState.RECOVERING, HealthState.INVALID)
                    and not any('assessment_error' in reason for reason in item.reasons)):
                # Only override aggregate validity when an individual metric was assessed;
                # upstream/temporal failures remain enforced by shared gates.
                state = HealthState.HEALTHY if metric_valid == 1 else HealthState.INVALID
                reasons = (metric + ('_valid' if metric_valid == 1 else '_invalid'),)
            elif metric is not None and aspect is HealthAspect.VALIDITY:
                state = HealthState.UNKNOWN
                reasons = (*reasons, metric + '_validity_unassessed')
            weight = self.weights[modality]['quality' if aspect is HealthAspect.SIGNAL_QUALITY else 'stability'] if aspect in (HealthAspect.SIGNAL_QUALITY, HealthAspect.TEMPORAL_STABILITY) else 0.0
            factors.append(ReliabilityFactor(aspect, state, weight, tuple(reasons)))
        gates = [f.state for f in factors[:3]]
        if any(s in (HealthState.UNAVAILABLE, HealthState.STALE, HealthState.INVALID, HealthState.FAILED) for s in gates):
            eligibility, score = Eligibility.INELIGIBLE, 0.0
        elif any('assessment_error' in reason for f in factors for reason in f.reasons):
            eligibility, score = Eligibility.UNKNOWN, None
        elif any(s not in (HealthState.HEALTHY, HealthState.RECOVERING) for s in gates):
            eligibility, score = Eligibility.UNKNOWN, None
        else:
            eligibility = Eligibility.ELIGIBLE
            score = max(0.0, 1.0 - sum(f.weight for f in factors[3:] if f.state in (HealthState.DEGRADED, HealthState.INVALID, HealthState.FAILED, HealthState.STALE, HealthState.UNAVAILABLE)))
        reasons = tuple(f'{f.aspect.value}:{f.state.value}' for f in factors)
        return ReliabilityObservation(sensor_id, modality, now, HealthDomain.PHYSICAL_SENSOR, score, eligibility, tuple(factors), reasons, provenance, metric)
