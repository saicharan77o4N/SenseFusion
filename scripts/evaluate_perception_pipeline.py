"""Benchmark full fire replay and independent staged acoustic recordings."""
from collections import Counter, defaultdict
from dataclasses import asdict
import json
from pathlib import Path
import statistics
import sys
import time

import numpy as np
import torch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.acquisition.mission_loader import build_pipeline
from src.acquisition.audio_sensor import AudioSensor
from src.perception.perception_pipeline import PerceptionPipeline
from src.perception.acoustic_perception import AcousticPerception
from src.perception.speech_detector import SpeechDetector
from scripts.evaluate_acoustic_perception import process_memory


def stats(values):
    if not values: return None
    return {'count':len(values),'median_ms':float(np.median(values)),
            'p95_ms':float(np.percentile(values,95)),'max_ms':max(values)}


def fire(config):
    statuses=defaultdict(Counter); latencies=defaultdict(list); observations=0
    matches=Counter(); episodes={}; inferences=Counter()
    start=time.perf_counter(); previous=None; elapsed_mission=0
    torch.cuda.reset_peak_memory_stats() if torch.cuda.is_available() else None
    with PerceptionPipeline(build_pipeline(ROOT/'config/missions/fire_scene_01.json'),config) as pipeline:
        while True:
            t=time.perf_counter(); item=pipeline.read(); dt=(time.perf_counter()-t)*1000
            if item is None: break
            observations+=1; latencies['observation'].append(dt)
            if previous is None: previous=item.timestamp_seconds
            elapsed_mission=item.timestamp_seconds-previous
            for name,value in item.components.items():
                statuses[name][value.status]+=1
                latency=getattr(value.evidence,'latency_ms',None)
                if value.status in ('success','partial','uncertain','no_speech') and latency is not None:
                    latencies[name].append(latency)
                if name in ('person','fire','thermal','yamnet','ast','speech') and latency is not None:
                    inferences[name] += 1
            acoustic=item.components['acoustic'].evidence
            if acoustic is not None:
                matches.update(m.category for m in acoustic.matches)
                for event in acoustic.events: episodes[event.event_id] = event.category
            if observations%1000==0: print('fire observations',observations,'mission seconds',round(item.timestamp_seconds,1),flush=True)
    wall=time.perf_counter()-start
    final_speech = pipeline.final_speech_result
    if final_speech is not None and getattr(final_speech.evidence,'latency_ms',None) is not None:
        inferences['speech'] += 1
    return {'observations':observations,'mission_seconds':elapsed_mission,'wall_seconds_including_load':wall,
        'playback_speed_including_load':elapsed_mission/wall,'statuses':{k:dict(v) for k,v in statuses.items()},
        'acoustic_match_counts':dict(matches),'unique_provisional_episodes':dict(Counter(episodes.values())),
        'completed_inferences':dict(inferences),'final_speech_result':None if final_speech is None else asdict(final_speech),
        'latencies':{k:stats(v) for k,v in latencies.items()},'memory':process_memory(),
        'gpu_peak_allocated_bytes':torch.cuda.max_memory_allocated() if torch.cuda.is_available() else None}


def audio_demo(filename):
    """Audio-only evaluation; inference never opens the annotation manifest."""
    acoustic=AcousticPerception();speech=SpeechDetector(); counts=defaultdict(Counter); matches=Counter(); episodes={}; inferences=Counter(); times=[]
    path=ROOT/'data/audio'/filename
    with AudioSensor(path,'yam',window_duration=1,hop_duration=.5) as y, \
         AudioSensor(path,'ast',window_duration=5,hop_duration=1) as a, \
         AudioSensor(path,'speech',window_duration=5,hop_duration=5) as s:
        duration=y._total/y.sample_rate
        for i in range(2,int(duration*2)+1):
            now=i/2; t=time.perf_counter()
            result=acoustic.process(now,y.read_at(now),a.read_at(now))
            counts['yamnet'][result.yamnet.status]+=1; counts['ast'][result.ast.status]+=1
            matches.update(m.category for m in result.matches)
            for event in result.events: episodes[event.event_id] = event.category
            for name, evidence in (('yamnet',result.yamnet),('ast',result.ast)):
                if evidence.latency_ms is not None: inferences[name] += 1
            hint=any(m.category=='speech' for m in result.matches)
            sp=speech.process(now,s.read_at(now),speech_hint=hint)
            counts['speech'][sp.status]+=1
            if sp.latency_ms is not None: inferences['speech'] += 1
            if sp.possible_distress: counts['speech']['possible_distress']+=1
            times.append((time.perf_counter()-t)*1000)
    return {'file':filename,'duration_seconds':duration,'statuses':{k:dict(v) for k,v in counts.items()},
            'acoustic_match_counts':dict(matches),'unique_provisional_episodes':dict(Counter(episodes.values())),
            'completed_inferences':dict(inferences),'observation_latency':stats(times)}


def main():
    out=ROOT/'outputs/perception_pipeline';out.mkdir(parents=True,exist_ok=True)
    cfg=json.loads((ROOT/'config/perception_pipeline.json').read_text(encoding='utf-8'))
    cfg['enabled']['speech']=True
    config=out/'benchmark_config.json';config.write_text(json.dumps(cfg,indent=2),encoding='utf-8')
    result={'fire':fire(config),'staged':[audio_demo('acoustic_demo.wav'),audio_demo('staged_speech_demo.wav')],
            'note':'Separate simulated recordings; no ground-truth annotations read during inference.'}
    (out/'results.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,indent=2))
if __name__=='__main__': main()
