"""Explainable demonstration rules over causal environmental readings."""
from collections import deque
from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class TriggeredRule:
    rule_id: str
    operator: str
    threshold: float
    severity: str
    basis: str = 'experimental demonstration'


@dataclass(frozen=True)
class EnvironmentalMetricEvidence:
    metric: str
    state: str
    measurement: Optional[float]
    units: str
    severity: str
    triggered_rules: tuple
    sensor_id: Optional[str]
    timestamp_seconds: Optional[float]
    age_seconds: Optional[float]
    provenance: dict
    trend: str
    uncertainty: tuple


@dataclass(frozen=True)
class EnvironmentalEvidence:
    timestamp_seconds: float
    metrics: dict
    limitations: tuple


class EnvironmentDetector:
    """Apply experimental rules, tracking only unique current source readings.

    Queries must be chronological. A replay restart needs a new detector instance.
    Trends compare the first and last unique readings in a bounded time window.
    """

    def __init__(self, config_path=None):
        path = Path(config_path) if config_path else Path(__file__).resolve().parents[2] / 'config/environment_perception.json'
        self.config = json.loads(path.read_text(encoding='utf-8'))
        cfg = self.config
        self.window = cfg['trend_window_seconds']
        self.min_samples = cfg['trend_min_samples']
        self.min_span = cfg['trend_min_span_seconds']
        self.max_samples = cfg['trend_max_samples']
        def number(x):
            return not isinstance(x, bool) and isinstance(x, (int, float)) and math.isfinite(x)
        if not number(self.window) or self.window <= 0 or not number(self.min_span) or not 0 <= self.min_span <= self.window:
            raise ValueError('Invalid trend time window')
        if any(isinstance(x, bool) or not isinstance(x, int) or x < 2 for x in (self.min_samples, self.max_samples)) or self.min_samples > self.max_samples:
            raise ValueError('Invalid trend sample limits')
        metrics = cfg['metrics']
        if set(metrics) != {'co_ppm', 'h2s_ppm', 'oxygen_percent', 'temperature_c'}:
            raise ValueError('Configuration must contain all four environmental metrics')
        ids = set()
        for metric in metrics.values():
            if (not isinstance(metric['units'], str) or not metric['units'] or
                any(not number(metric[k]) for k in ('minimum', 'maximum', 'trend_delta')) or
                metric['minimum'] >= metric['maximum'] or metric['trend_delta'] <= 0 or
                not isinstance(metric['rules'], list)):
                raise ValueError('Invalid metric configuration')
            for rule in metric['rules']:
                if (not isinstance(rule['id'], str) or not rule['id'] or rule['id'] in ids or
                    rule['operator'] not in ('>=', '<=') or rule['severity'] not in ('warning', 'critical') or
                    not number(rule['value']) or not metric['minimum'] <= rule['value'] <= metric['maximum']):
                    raise ValueError('Invalid or duplicate experimental rule')
                ids.add(rule['id'])
        self.history = {name: deque(maxlen=self.max_samples) for name in metrics}
        self.last_reading = {name: None for name in metrics}
        self.last_query = None

    def _metric(self, name, reading, state, age, now):
        cfg = self.config['metrics'][name]
        uncertainty = ['Experimental rules are not exposure assessment or safety certification']
        sensor_id = getattr(reading, 'sensor_id', None)
        stamp = getattr(reading, 'timestamp_seconds', None)
        provenance = dict(getattr(reading, 'provenance', {}) or {})
        raw = getattr(reading, 'measurements', {}).get(name) if reading is not None else None
        numeric = not isinstance(raw, bool) and isinstance(raw, (int, float)) and math.isfinite(raw)
        value = float(raw) if numeric else None
        if state == 'unavailable' and reading is None:
            status = 'unavailable'
        elif state not in ('current', 'stale') or reading is None:
            status = 'invalid'
        elif (not numeric or not cfg['minimum'] <= value <= cfg['maximum'] or
              not isinstance(stamp, (int, float)) or isinstance(stamp, bool) or not math.isfinite(stamp) or
              stamp > now or not isinstance(age, (int, float)) or isinstance(age, bool) or not math.isfinite(age) or age < 0 or
              not math.isclose(now - stamp, age, abs_tol=1e-6, rel_tol=1e-9) or not sensor_id):
            status = 'invalid'
        else:
            status = state
        rules = []
        trend = 'insufficient_history'
        history = self.history[name]
        while history and history[0][0] < now - self.window:
            history.popleft()
        if status == 'current':
            previous = self.last_reading[name]
            if previous and (sensor_id != previous[2] or stamp < previous[0] or (stamp == previous[0] and value != previous[1])):
                status = 'invalid'
                uncertainty.append('Sensor identity changed, timestamp moved backwards, or a repeated reading changed')
            else:
                if previous is None or stamp > previous[0]:
                    self.last_reading[name] = (stamp, value, sensor_id)
                    if stamp >= now - self.window:
                        history.append((stamp, value, sensor_id))
                if len(history) >= self.min_samples and history[-1][0] - history[0][0] >= self.min_span:
                    delta = history[-1][1] - history[0][1]
                    trend = 'rising' if delta >= cfg['trend_delta'] else 'falling' if delta <= -cfg['trend_delta'] else 'stable'
                for rule in cfg['rules']:
                    if (rule['operator'] == '>=' and value >= rule['value']) or (rule['operator'] == '<=' and value <= rule['value']):
                        rules.append(TriggeredRule(rule['id'], rule['operator'], rule['value'], rule['severity']))
        if status != 'current':
            uncertainty.append(f'{status} measurement cannot establish current conditions')
        severity = 'unknown' if status != 'current' else ('critical' if any(r.severity == 'critical' for r in rules) else 'warning' if rules else 'no_rule_triggered')
        return EnvironmentalMetricEvidence(name, status, value, cfg['units'], severity, tuple(rules), sensor_id,
                                           stamp, age, provenance, trend, tuple(uncertainty))

    def process(self, observation):
        """Analyze an EnvironmentalObservation without asserting safety or exposure dose."""
        now = observation.video.timestamp_seconds
        if isinstance(now, bool) or not isinstance(now, (int, float)) or not math.isfinite(now):
            raise ValueError('Observation timestamp must be finite')
        if self.last_query is not None and now < self.last_query:
            raise ValueError('Observation timestamps must be nondecreasing; create a new detector for replay restart')
        self.last_query = now
        values = {}
        for name in self.config['metrics']:
            gas = name != 'temperature_c'
            values[name] = self._metric(name, observation.gas if gas else observation.temperature,
                observation.gas_state if gas else observation.temperature_state,
                observation.gas_age_seconds if gas else observation.temperature_age_seconds, now)
        return EnvironmentalEvidence(now, values, ('No spatial extrapolation or safety certification',
            'Instantaneous demonstration rules are not TWA, ceiling compliance or IDLH assessment'))
