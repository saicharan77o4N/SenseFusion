"""Measure isolated CPU Whisper load, recognition and process working set."""
import json
from pathlib import Path
import statistics
import sys

import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from scripts.evaluate_acoustic_perception import process_memory
from src.acquisition.audio_sensor import AudioSelection,AudioWindow
from src.acquisition.simulate_audio import read_audio
from src.perception.speech_detector import SpeechDetector


def main():
    before=process_memory(); detector=SpeechDetector();after_load=process_memory();times=[]
    samples=read_audio(str(ROOT/'data/audio/staged_speech/distress_trapped.wav'),16000)
    np.clip(samples,-1,1,out=samples)
    for i in range(5):
        end=i*10+len(samples)/16000
        w=AudioWindow('bench',str(i),0,len(samples)/16000,16000,samples,{'source':'synthetic TTS'},i*10)
        r=detector.process(end,AudioSelection(w,0,'new',True),speech_hint=True)
        if r.status not in ('success','partial'):raise RuntimeError(f'{r.status}: {r.error}')
        times.append(r.latency_ms)
    result={'model_load_ms':detector.model_loading_ms,'first_inference_ms':times[0],
            'warm_median_ms':statistics.median(times[1:]),'sample_seconds':len(samples)/16000,
            'before':before,'after_load':after_load,'after_inference':process_memory(),
            'note':'Working set is process-wide, including Python and libraries; difference is approximate, not isolated model RSS.'}
    out=ROOT/'outputs/speech_perception';out.mkdir(parents=True,exist_ok=True)
    (out/'benchmark.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,indent=2))
if __name__=='__main__':main()
