"""Measure a short default-versus-reduced-rate replay; defaults remain untouched."""
import json
from pathlib import Path
import sys
import time
from collections import Counter

import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.acquisition.mission_loader import build_pipeline
from src.perception.perception_pipeline import PerceptionPipeline


def run(config):
    load=time.perf_counter(); p=PerceptionPipeline(build_pipeline(ROOT/'config/missions/fire_scene_01.json'),config)
    initialization=time.perf_counter()-load; durations=[]; counts=Counter(); start=time.perf_counter(); last=0.
    try:
        while True:
            tick=time.perf_counter_ns(); item=p.read(); elapsed=(time.perf_counter_ns()-tick)/1e6
            if item is None: break
            durations.append(elapsed); last=item.timestamp_seconds
            for name,c in item.components.items():
                if getattr(c.evidence,'latency_ms',None) is not None and c.status in ('success','partial','no_speech','uncertain'): counts[name]+=1
            if last>=20.: break
    finally: p.close()
    wall=time.perf_counter()-start
    return {'observations':len(durations),'mission_seconds':last,'processing_seconds':wall,'initialization_seconds':initialization,
            'playback_speed_excluding_load':last/wall,'median_ms':float(np.median(durations)),
            'p95_ms':float(np.percentile(durations,95)),'completed_inferences':dict(counts),'load_errors':p._load_errors}


def main():
    config=ROOT/'config/perception_pipeline.json'; settings=json.loads(config.read_text(encoding='utf-8'))
    reduced=json.loads(json.dumps(settings)); reduced['rates_hz']['fire']=1.; reduced['rates_hz']['person']=2.5
    path=ROOT/'outputs/step28_reduced_schedule.json'; path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(reduced,indent=2),encoding='utf-8')
    result={'slice':'first 20 seconds of fire_scene_01','default':run(config),'reduced':run(path),
            'reduced_rates_hz':reduced['rates_hz'],
            'limitations':'Throughput experiment only; no accuracy or missed-event comparison. Default configuration unchanged.'}
    output=ROOT/'docs/STEP28_SCHEDULING.json'; output.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,indent=2))


if __name__=='__main__': main()
