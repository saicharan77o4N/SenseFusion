"""Create a separate simulated speech demo and evaluation-only annotations."""
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.acquisition.simulate_audio import AudioEvent,generate_audio,write_outputs


def main():
    root=ROOT/'data/audio/staged_speech'
    cases=json.loads((root/'annotations.json').read_text(encoding='utf-8-sig'))['samples']
    events=[]
    for index,case in enumerate(cases):
        events.append(AudioEvent(case['evaluation_label'],str(root/case['file']),2+index*6,5,.8,False,
            {'provenance':case['provenance'],'voice':case['voice']}))
    cough=ROOT/'data/audio/sources/esc50/coughing/1-19111-A-24.wav'
    engine=ROOT/'data/audio/sources/esc50/engine/1-18527-A-44.wav'
    events.extend([AudioEvent('cough_control',str(cough),46,5,.7,False,{'dataset':'ESC-50'}),
                   AudioEvent('engine_background',str(engine),0,55,.08,True,{'dataset':'ESC-50'})])
    audio,metadata=generate_audio(events,duration=55,sample_rate=16000,seed=42)
    metadata['provenance']='Staged Windows text-to-speech and ESC-50 effects; not an actual distress call or fire video audio.'
    metadata['license']='Includes ESC-50 CC BY-NC 3.0 sources; check terms before redistribution.'
    write_outputs(audio,metadata,str(ROOT/'data/audio/staged_speech_demo.wav'),str(ROOT/'data/audio/staged_speech_demo_events.json'),events)
    print('Generated 55-second staged speech demo and separate annotations')
if __name__=='__main__':main()
