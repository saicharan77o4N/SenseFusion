"""Deterministic synthetic fusion examples and fusion-only benchmark."""
from dataclasses import replace
from pathlib import Path
import statistics
import sys
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.evaluate_failure_injection import make_observation
from src.fusion import FusionEngine
from src.perception.detection import Detection, DetectionResult
from src.perception.perception_pipeline import ComponentResult, PerceptionObservation
from src.sensor_health import SensorHealthMonitor, ReliabilityScorer


def build(kind):
    mission = make_observation(1)
    frame = mission.environment.video.frames['rgb']
    if kind == 'black': mission.environment.video.frames['rgb'] = replace(frame, frame=np.zeros_like(frame.frame))
    if kind == 'missing': mission.environment.video.frames['rgb'] = None
    det = Detection(0,'person',.8,(1,1,10,10),'rgb',1,{'model':'synthetic'})
    components = {'person':ComponentResult('success' if kind != 'missing' else 'unavailable', 1, evidence=DetectionResult('success',(det,)),measurement_id='rgb|1|1',content_revision=''),
                  'fire':ComponentResult('success', 1, evidence=DetectionResult('success'),measurement_id='rgb|1|1',content_revision=''),
                  'thermal':ComponentResult('unavailable'), 'yamnet':ComponentResult('unavailable'),
                  'ast':ComponentResult('unavailable'), 'speech':ComponentResult('unavailable')}
    health = SensorHealthMonitor().assess_mission(mission, 1, components)
    return PerceptionObservation(1, mission, components, health, reliability=ReliabilityScorer.from_file().assess(health))


def main():
    for name in ('healthy','black','missing'):
        obs = build(name)
        engine = FusionEngine()
        report = engine.assess(obs)
        print(name, {a.task: {'support':a.support, 'coverage':a.coverage, 'uncertainty':a.uncertainty} for a in report.assessments if a.task in ('person','fire')})
        durations=[]
        for _ in range(5000):
            start = time.perf_counter_ns()
            engine.assess(obs)
            durations.append((time.perf_counter_ns()-start)/1e6)
        durations.sort()
        print('{} fusion_only n=5000 median_ms={:.4f} p95_ms={:.4f} max_ms={:.4f}'.format(name,statistics.median(durations),durations[4749],durations[-1]))


if __name__ == '__main__': main()
