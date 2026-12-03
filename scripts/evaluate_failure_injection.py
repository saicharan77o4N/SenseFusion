"""Synthetic failure demonstration; no models or source datasets are opened."""
import statistics
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.acquisition.audio_sensor import AudioWindow
from src.acquisition.environment_pipeline import EnvironmentalObservation
from src.acquisition.failure_injection import FailureInjector, FailureInterval, FailureMode, ALLOWED
from src.acquisition.mission_pipeline import MissionObservation
from src.acquisition.numeric_sensor import SensorReading
from src.acquisition.replay_engine import MultimodalObservation
from src.acquisition.video_sensor import SensorFrame
from src.sensor_health import HealthAspect, HealthDomain, HealthState, ReliabilityScorer, SensorHealthMonitor


def make_observation(now):
    rng = np.random.default_rng(int(now) + 100)
    frames = {name: SensorFrame(name, int(now), now, rng.integers(20, 235, (128, 192, 3), dtype=np.uint8)) for name in ('rgb', 'thermal')}
    gas = SensorReading('gas', now, {'co_ppm': 1., 'h2s_ppm': 2., 'oxygen_percent': 20.}, {'source': 'synthetic'})
    temp = SensorReading('temperature', now, {'temperature_c': 22.}, {'source': 'synthetic'})
    env = EnvironmentalObservation(MultimodalObservation(now, frames), gas, temp, 0., 0., 'current', 'current')
    sample_indices = np.arange(16000, dtype=np.float64) + (now - 1) * 16000
    samples = (.1 * np.sin(sample_indices * .1)).astype(np.float32)
    audio = AudioWindow('audio', str(now), now-1, now, 16000, samples, {'source': 'synthetic'}, 0.)
    return MissionObservation(env, audio, 0., 'new', True)


def evaluate(name, injector, expected):
    monitor, scorer = SensorHealthMonitor(), ReliabilityScorer.from_file()
    found, latencies, baseline, clean_warnings = {}, [], None, []
    for now in range(1, 8):
        source = make_observation(now)
        start = time.perf_counter_ns()
        injected, state = injector.apply_mission(source, now)
        latencies.append((time.perf_counter_ns() - start) / 1e6)
        report = monitor.assess_mission(injected, now)
        reliability = scorer.assess(report)
        if name == 'clean':
            clean_warnings.extend((now, x.modality, x.aspect.value, x.state.value) for x in report.observations
                if x.domain is not HealthDomain.AI_DETECTOR and x.state in
                (HealthState.DEGRADED, HealthState.STALE, HealthState.UNAVAILABLE, HealthState.INVALID, HealthState.FAILED))
        if now == 1:
            baseline = {m: {'states': [(x.aspect.value, x.state.value) for x in report.observations
                         if x.modality == m and x.domain is not HealthDomain.AI_DETECTOR],
                         'score': next((x.score for x in reliability.observations if x.modality == m and x.metric is None), None)}
                        for m in ALLOWED}
        if 2 <= now < 5:
            for modality, mode in expected.items():
                items = [x for x in report.observations if x.modality == modality and x.domain is not HealthDomain.AI_DETECTOR]
                required = {FailureMode.UNAVAILABLE: HealthAspect.AVAILABILITY, FailureMode.INVALID: HealthAspect.VALIDITY,
                    FailureMode.STALE: HealthAspect.FRESHNESS, FailureMode.FROZEN: HealthAspect.TEMPORAL_STABILITY}.get(mode, HealthAspect.SIGNAL_QUALITY)
                warnings = [x for x in items if x.aspect is required and x.state in (HealthState.DEGRADED, HealthState.STALE, HealthState.UNAVAILABLE, HealthState.INVALID, HealthState.FAILED)]
                if warnings and modality not in found:
                    score = next((x.score for x in reliability.observations if x.modality == modality and x.metric is None), None)
                    found[modality] = (now-2, [(x.aspect.value, x.state.value) for x in warnings], score)
        if now == 6:
            recovered = {m: {'states': [(x.aspect.value, x.state.value) for x in report.observations if x.modality == m and x.aspect in (HealthAspect.AVAILABILITY, HealthAspect.FRESHNESS)],
                             'score': next((x.score for x in reliability.observations if x.modality == m and x.metric is None), None)} for m in expected}
    if name == 'clean':
        print('clean_baseline=', baseline)
        print('clean_unexpected_warnings=', clean_warnings)
    print(name, 'detected=', found, 'missed=', sorted(set(expected)-set(found)), 'restoration=', recovered,
          'inject_median_ms={:.4f}'.format(statistics.median(latencies)))


def main():
    evaluate('clean', FailureInjector(), {})
    for modality, modes in ALLOWED.items():
        for mode in sorted(modes, key=lambda m: m.value):
            evaluate(modality + ':' + mode.value, FailureInjector([FailureInterval(modality, mode, 2, 5)]), {modality: mode})
    intervals = [FailureInterval(m, mode, 2, 5) for m, mode in
        (('rgb', FailureMode.BLACKOUT), ('thermal', FailureMode.LOW_CONTRAST), ('audio', FailureMode.CLIPPING),
         ('gas', FailureMode.STALE), ('temperature', FailureMode.INVALID))]
    evaluate('simultaneous', FailureInjector(intervals), {x.modality: x.mode for x in intervals})
    demo = FailureInjector.from_file(Path(__file__).resolve().parents[1] / 'config/failure_demo.json')
    print('configured_demo_intervals=', len(demo.intervals))
    baseline, injected = [], []
    injector = FailureInjector([FailureInterval('rgb', FailureMode.BLUR, 1, 1000), FailureInterval('audio', FailureMode.NOISE, 1, 1000)])
    for now in range(1, 501):
        source = make_observation(now)
        start = time.perf_counter_ns()
        _ = source.environment.video.frames.get('rgb')
        baseline.append((time.perf_counter_ns()-start)/1e6)
        start = time.perf_counter_ns()
        injector.apply_mission(source, now)
        injected.append((time.perf_counter_ns()-start)/1e6)
    for name, values in (('disabled_access', baseline), ('injected_transform', injected)):
        values.sort()
        print(name, 'n=500 median_ms={:.4f} p95_ms={:.4f}'.format(statistics.median(values), values[474]))


if __name__ == '__main__': main()
