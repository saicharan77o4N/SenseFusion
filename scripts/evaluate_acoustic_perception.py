"""Run both acoustic models before reading evaluation-only event annotations."""
from dataclasses import asdict
import json
import ctypes
from pathlib import Path
import statistics
import sys
import wave

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.acquisition.audio_sensor import AudioSensor
from src.perception.acoustic_perception import AcousticPerception

MAPPING={'coughing':'cough','crackling_fire':'fire_crackle','siren':'siren','glass_breaking':'glass_like',
         'engine':'machinery','engine_background':'machinery','pitched_scream_effect':'scream',
         'fireworks_explosion_like_proxy':'explosion_like'}


def process_memory():
    """Return process-wide Windows working-set and peak, including all libraries."""
    class Counters(ctypes.Structure):
        _fields_=[('cb',ctypes.c_ulong),('faults',ctypes.c_ulong),('peak_working_set',ctypes.c_size_t),
                  ('working_set',ctypes.c_size_t),('peak_paged_pool',ctypes.c_size_t),('paged_pool',ctypes.c_size_t),
                  ('peak_nonpaged_pool',ctypes.c_size_t),('nonpaged_pool',ctypes.c_size_t),
                  ('pagefile',ctypes.c_size_t),('peak_pagefile',ctypes.c_size_t)]
    try:
        counters=Counters();counters.cb=ctypes.sizeof(counters)
        kernel=ctypes.WinDLL('kernel32');psapi=ctypes.WinDLL('psapi')
        kernel.GetCurrentProcess.restype=ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes=[ctypes.c_void_p,ctypes.POINTER(Counters),ctypes.c_ulong]
        if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(),ctypes.byref(counters),counters.cb):return None
        return {'working_set_bytes':counters.working_set,'process_lifetime_peak_bytes':counters.peak_working_set}
    except (AttributeError,OSError):return None


def evaluate(audio, annotations):
    detector=AcousticPerception()
    if any(v is None for v in detector.detectors.values()):raise RuntimeError(f'Model load failure: {detector.load_errors}')
    with wave.open(str(audio),'rb') as wav:duration=wav.getnframes()/wav.getframerate()
    rows=[];events={};yam_latency=[];ast_latency=[];total_latency=[];gpu=[]
    with AudioSensor(audio,'yamnet',window_duration=1,hop_duration=.5,provenance={'data_source':'simulated demo' if 'demo' in audio.name else 'simulated mission'}) as y, \
         AudioSensor(audio,'ast',window_duration=5,hop_duration=1,provenance={'data_source':'simulated demo' if 'demo' in audio.name else 'simulated mission'}) as a:
        for tick in range(2,int(duration*2)+1):
            now=tick/2
            observation=detector.process(now,y.read_at(now),a.read_at(now))
            if observation.yamnet.status=='success':yam_latency.append(observation.yamnet.latency_ms)
            if observation.ast.status=='success':
                ast_latency.append(observation.ast.latency_ms)
                gpu.append(detector.detectors['ast'].runner.last_gpu_peak_bytes)
            total_latency.append(observation.latency_ms)
            for event in observation.events:
                if event.event_id not in events:
                    events[event.event_id]={'category':event.category,'start':event.first_observation_seconds,'end':event.last_observation_seconds,
                                            'models':set(), 'max_score':0.0}
                e=events[event.event_id];e['end']=event.last_observation_seconds
                for item in event.evidence:e['models'].add(item.model);e['max_score']=max(e['max_score'],item.score)
            rows.append({'timestamp':now,'yamnet_status':observation.yamnet.status,'ast_status':observation.ast.status,
                         'matches':[asdict(m) for m in observation.matches],
                         'event_ids':[e.event_id for e in observation.events]})
    episodes=[{'id':key,**{**value,'models':sorted(value['models'])}} for key,value in events.items()]
    # Labels are accessed only once all classifications for this recording finish.
    truth=json.loads(annotations.read_text(encoding='utf-8'))['events']
    evaluated=[]
    for e in truth:
        category=MAPPING.get(e['label'])
        if not category:continue
        overlaps=[x for x in episodes if x['category']==category and x['end']>=e['start_seconds'] and x['start']<=e['end_seconds']+5]
        evaluated.append({'label':e['label'],'start':e['start_seconds'],'end':e['end_seconds'],
                          'candidate_episodes':len(overlaps),'models':sorted({m for x in overlaps for m in x['models']})})
    return {'audio':str(audio.relative_to(ROOT)),'duration_seconds':duration,'yamnet_inferences':len(yam_latency),'ast_inferences':len(ast_latency),
            'combined_median_ms':statistics.median(total_latency),'combined_p95_ms':float(__import__('numpy').percentile(total_latency,95)),
            'yamnet_median_ms':statistics.median(yam_latency),'ast_median_ms':statistics.median(ast_latency),
            'gpu_peak_allocated_bytes':max(gpu) if gpu else None,'process_memory':process_memory(),
            'episodes':episodes,'annotation_comparison':evaluated,'observations':rows}


def main():
    items=[('fire_scene_01.wav','fire_scene_01_events.json'),('acoustic_demo.wav','acoustic_demo_events.json')]
    results=[evaluate(ROOT/'data/audio'/wav,ROOT/'data/audio'/events) for wav,events in items]
    out=ROOT/'outputs/acoustic_perception';out.mkdir(parents=True,exist_ok=True)
    (out/'results.json').write_text(json.dumps({'warning':'Simulated audio; candidate episodes are not verified rescue events.',
                                               'recordings':results},indent=2),encoding='utf-8')
    print(json.dumps([{k:v for k,v in r.items() if k not in ('observations','episodes')} for r in results],indent=2))


if __name__=='__main__':main()
