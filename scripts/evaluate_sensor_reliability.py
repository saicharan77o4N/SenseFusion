"""Evaluate provisional scores and scorer-only latency on synthetic health."""
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.sensor_health import (HealthAspect as A, HealthDomain as D, HealthState as S,
                               ReliabilityScorer, SensorHealthObservation, SensorHealthReport)


def sample(degraded=False):
    items = []
    for modality in ('rgb', 'thermal', 'audio', 'gas', 'temperature'):
        for aspect, domain, state in (
            (A.AVAILABILITY, D.PHYSICAL_SENSOR, S.HEALTHY),
            (A.FRESHNESS, D.PHYSICAL_SENSOR, S.HEALTHY),
            (A.VALIDITY, D.DATA_QUALITY, S.HEALTHY),
            (A.SIGNAL_QUALITY, D.DATA_QUALITY, S.DEGRADED if degraded and modality in ('rgb', 'thermal', 'audio') else S.UNKNOWN),
            (A.TEMPORAL_STABILITY, D.DATA_QUALITY, S.DEGRADED if degraded and modality == 'audio' else S.UNKNOWN)):
            metrics = {'co_ppm_valid': 1., 'h2s_ppm_valid': 1., 'oxygen_percent_valid': 1.} if modality == 'gas' and aspect is A.VALIDITY else {}
            items.append(SensorHealthObservation(modality, modality, domain, aspect, state, 1., 1., 0., {'source': 'synthetic'}, (), metrics))
    for detector in ('yamnet', 'ast', 'speech'):
        items.append(SensorHealthObservation(detector, 'audio', D.AI_DETECTOR, A.EXECUTION, S.HEALTHY, 1., 1., 0., {'consumer_of': 'audio'}))
    return SensorHealthReport(1., tuple(items))


def main():
    scorer = ReliabilityScorer.from_file()
    for scenario in ('healthy', 'degraded'):
        health = sample(scenario == 'degraded')
        result = scorer.assess(health)
        print(scenario, {o.sensor_id: o.score for o in result.observations if o.metric is None and o.domain is D.PHYSICAL_SENSOR})
        times = []
        for _ in range(5000):
            start = time.perf_counter_ns()
            scorer.assess(health)
            times.append((time.perf_counter_ns() - start) / 1e6)
        times.sort()
        print('{} n=5000 median_ms={:.4f} p95_ms={:.4f} max_ms={:.4f}'.format(scenario, statistics.median(times), times[4749], times[-1]))


if __name__ == '__main__':
    main()
