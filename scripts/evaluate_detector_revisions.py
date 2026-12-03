"""Small real-backend duplicate/revision and direct disconnect probe; no labels."""
from dataclasses import replace
from collections import Counter
import json
from pathlib import Path
import sys

import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.acquisition.audio_sensor import AudioSensor, AudioSelection
from src.acquisition.video_sensor import SensorFrame
from src.perception.rgb_detector import RGBDetector
from src.perception.audio_detector import AudioDetector
from src.perception.ast_audio_detector import ASTAudioDetector
from src.perception.speech_detector import SpeechDetector
from src.perception.perception_pipeline import PerceptionPipeline
from src.acquisition.mission_loader import build_pipeline
from src.acquisition.failure_injection import FailureInjector, FailureInterval, FailureMode


def shared_readers():
    cfg=json.loads((ROOT/'config/perception_pipeline.json').read_text(encoding='utf-8'))
    cfg['enabled']['speech']=True
    path=ROOT/'outputs/step28_speech_probe.json'; path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(cfg,indent=2),encoding='utf-8')
    injector=FailureInjector([FailureInterval('audio',FailureMode.CLIPPING,6,7),
                             FailureInterval('audio',FailureMode.UNAVAILABLE,8,9)])
    pipeline=PerceptionPipeline(build_pipeline(ROOT/'config/missions/fire_scene_01.json'),path,failure_injector=injector)
    phases={name:{detector:Counter() for detector in ('yamnet','ast','speech')} for name in ('before','clipping','disconnected','restoring')}
    speech_results=[]
    try:
        while True:
            item=pipeline.read()
            if item is None or item.timestamp_seconds>=15: break
            t=item.timestamp_seconds
            phase='before' if t<6 else 'clipping' if t<7 else 'disconnected' if 8<=t<9 else 'restoring'
            for name in ('yamnet','ast','speech'):
                phases[phase][name][item.components[name].status]+=1
            speech=item.components['speech']
            if speech.status in ('success','partial','uncertain','no_speech','stale','superseded'):
                speech_results.append({'decision_seconds':t,'status':speech.status,
                    'source_seconds':speech.source_timestamp_seconds,'age_seconds':speech.age_seconds})
    finally: pipeline.close()
    return {'phase_statuses':{p:{d:dict(counts) for d,counts in detectors.items()} for p,detectors in phases.items()},
            'load_errors':pipeline._load_errors,'reader_errors':pipeline._reader_errors,
            'final_speech_status':getattr(pipeline.final_speech_result,'status',None),
            'speech_results':speech_results,
            'limitation':'One real-model replay with simulated mission audio; phase counters do not prove all asynchronous transitions.'}


def main():
    cap=cv2.VideoCapture(str(ROOT/'data/rgb/fire_scene_01.mp4'))
    ok,image=cap.read(); cap.release()
    if not ok: raise RuntimeError('Cannot read RGB video')
    rgb=RGBDetector(); frame=SensorFrame('rgb',0,0.,image)
    first=rgb.infer(frame); changed=rgb.infer(replace(frame,frame=np.zeros_like(image),content_revision='black'))
    disconnected=rgb.infer(None); restored=rgb.infer(replace(frame,frame_index=1,timestamp_seconds=1.))
    result={'rgb':{'first':first.status,'same_identity_revised':changed.status,
        'revised_detections':len(changed.detections),'disconnected':disconnected.status,'restored':restored.status}}
    with AudioSensor(ROOT/'data/audio/staged_speech_demo.wav','microphone',window_duration=5,hop_duration=1) as source:
        initial=source.read_at(5.); later=source.read_at(10.)
    changed_window=replace(initial.window,samples=np.zeros_like(initial.window.samples),content_revision='silence')
    revised=replace(initial,window=changed_window)
    for name,detector in (('yamnet',AudioDetector()),('ast',ASTAudioDetector()),('speech',SpeechDetector())):
        def run(t,selection):
            return detector.process(t,selection,speech_hint=True) if name=='speech' else detector.process(selection)
        a=run(5.,initial); b=run(5.,revised); c=run(5.,None); d=run(10.,later)
        result[name]={'first':a.status,'first_latency_ms':a.latency_ms,'same_identity_revised':b.status,
            'revised_scores':len(getattr(b,'raw_scores',())),'revised_segments':len(getattr(b,'segments',())),
            'disconnected':c.status,'restored':d.status}
    result['shared_reader_replay']=shared_readers()
    output=ROOT/'docs/STEP28_DETECTOR_REVISIONS.json'
    output.write_text(json.dumps(result,indent=2),encoding='utf-8'); print(json.dumps(result,indent=2))


if __name__=='__main__': main()
