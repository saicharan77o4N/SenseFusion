"""Evaluate staged speech and periodic Whisper inference; labels opened last."""
from dataclasses import asdict
import json
from pathlib import Path
import statistics
import sys

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.acquisition.audio_sensor import AudioSelection,AudioSensor,AudioWindow
from src.acquisition.simulate_audio import read_audio
from src.perception.speech_detector import SpeechDetector


def main():
    detector=SpeechDetector();rows=[]
    staged=ROOT/'data/audio/staged_speech'
    sources=[('staged',p) for p in sorted(staged.glob('*.wav'))]
    for category in ('coughing','engine'):
        sources += [(category,p) for p in sorted((ROOT/'data/audio/sources/esc50'/category).glob('*.wav'))]
    for index,(kind,path) in enumerate(sources):
        data=read_audio(str(path),16000);np.clip(data,-1,1,out=data)
        duration=len(data)/16000; offset=index*20
        w=AudioWindow(kind,str(path),0,duration,16000,data,{'source':kind},offset)
        result=detector.process(offset+duration,AudioSelection(w,0,'new',True),speech_hint=True)
        rows.append({'kind':kind,'file':path.name,'result':asdict(result)})
        print('isolated',path.name,result.status,result.possible_distress,flush=True)
    samples=np.zeros(48000,np.float32);offset=len(sources)*20
    w=AudioWindow('silence','silence',0,3,16000,samples,{'source':'synthetic silence'},offset)
    rows.append({'kind':'silence','file':'silence','result':asdict(detector.process(offset+3,AudioSelection(w,0,'new',True),speech_hint=True))})
    # Independent detector instances avoid cross-recording replay state.
    recordings=[]
    for filename in ('fire_scene_01.wav','staged_speech_demo.wav'):
        detector=SpeechDetector();items=[]
        with AudioSensor(ROOT/'data/audio'/filename,'speech',window_duration=5,hop_duration=5,
                         provenance={'data_source':'simulated audio'},max_age=1) as sensor:
            end=5
            while True:
                selected=sensor.read_at(end)
                if selected.window is None or selected.state=='stale' or selected.window.mission_end_timestamp<end-1e-6:break
                result=detector.process(end,selected,speech_hint=False)
                items.append(asdict(result));print(filename,end,result.status,result.possible_distress,flush=True)
                end+=5
        recordings.append({'file':filename,'model_load_ms':detector.model_loading_ms,'windows':items})
    # Evaluation labels and ground-truth event times are accessed after inference.
    truth=json.loads((staged/'annotations.json').read_text(encoding='utf-8-sig'))
    known={item['file']:item for item in truth['samples']}
    for row in rows:
        if row['file'] in known:row['evaluation_label']=known[row['file']]['evaluation_label'];row['intended_text']=known[row['file']]['intended_text']
    for rec,ann in zip(recordings,('fire_scene_01_events.json','staged_speech_demo_events.json')):
        rec['annotations']=json.loads((ROOT/'data/audio'/ann).read_text(encoding='utf-8'))['events']
    durations=[x['result']['latency_ms'] for x in rows if x['result']['latency_ms'] is not None]
    out=ROOT/'outputs/speech_perception';out.mkdir(parents=True,exist_ok=True)
    result={'provenance':'Staged text-to-speech and synthetic audio; not real rescue calls.',
            'isolated_median_ms':statistics.median(durations),'clips':rows,'recordings':recordings}
    (out/'results.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print('isolated median ms',result['isolated_median_ms'],'output',out/'results.json')
if __name__=='__main__':main()
