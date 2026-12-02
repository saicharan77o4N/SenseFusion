"""Generate a simulated demo track and separate evaluation annotations."""
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.acquisition.simulate_audio import AudioEvent,generate_audio,write_outputs


def main():
    commons=json.loads((ROOT/'data/audio/sources/commons/manifest.json').read_text(encoding='utf-8'))
    demo=json.loads((ROOT/'data/audio/sources/esc50_demo/manifest.json').read_text(encoding='utf-8'))
    esc=json.loads((ROOT/'data/audio/sources/esc50/manifest.json').read_text(encoding='utf-8'))
    scream=next(s for s in commons['samples'] if s['file']=='Scream-c.wav')
    firework=next(s for s in demo['samples'] if s['label']=='fireworks')
    engine=next(s for s in esc['samples'] if s['original_label']=='engine')
    events=[AudioEvent('engine_background',str(ROOT/engine['path']),0,30,.12,True,engine),
            AudioEvent('pitched_scream_effect',str(ROOT/'data/audio/sources/commons'/scream['file']),6,1,.8,False,scream),
            AudioEvent('fireworks_explosion_like_proxy',str(ROOT/firework['path']),16,5,.6,False,firework)]
    audio,metadata=generate_audio(events,duration=30,sample_rate=16000,seed=42)
    metadata['provenance']='Simulated demo; staged scream-like sound and fireworks, not real distress or an actual explosion.'
    metadata['license_warning']='Source licenses include CC BY-SA 4.0 and ESC-50 CC BY-NC 3.0; review compatibility before redistribution.'
    write_outputs(audio,metadata,str(ROOT/'data/audio/acoustic_demo.wav'),str(ROOT/'data/audio/acoustic_demo_events.json'),events)
    print('Generated 30-second simulated demo and separate annotations')


if __name__=='__main__':main()
