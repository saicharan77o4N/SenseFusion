"""Evaluate the simulated demo, then compare with its separate annotations."""
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.acquisition.audio_sensor import AudioSensor
from src.perception.audio_detector import AudioDetector
from src.perception.ast_audio_detector import ASTAudioDetector


def main():
    path=ROOT/'data/audio/acoustic_demo.wav'
    ast,yam=ASTAudioDetector(),AudioDetector()
    target=('Screaming','Shout','Explosion','Fireworks')
    records={'ast':[],'yamnet':[]}
    with AudioSensor(path,'ast',window_duration=5,hop_duration=1,provenance={'source':'simulated demo'}) as aa, \
         AudioSensor(path,'yam',window_duration=1,hop_duration=.5,provenance={'source':'simulated demo'}) as yy:
        for tick in range(2,61):
            now=tick*.5
            for name,detector,sensor in (('ast',ast,aa),('yamnet',yam,yy)):
                evidence=detector.process(sensor.read_at(now))
                if evidence.status in ('unavailable','repeated'): continue
                if evidence.status!='success': raise RuntimeError(evidence.error)
                records[name].append({'start':evidence.model_input_start_seconds,'end':evidence.source_end_seconds,
                    'scores':{label:evidence.raw_scores[detector.labels.index(label)] for label in target if label in detector.labels}})
    # Ground truth is loaded only after the inference loops.
    events=json.loads((ROOT/'data/audio/acoustic_demo_events.json').read_text(encoding='utf-8'))['events']
    summary=[]
    for e in events:
        if e['label']=='engine_background': continue
        labels=('Screaming','Shout') if e['label']=='pitched_scream_effect' else ('Explosion','Fireworks')
        row={'event':e['label'],'start':e['start_seconds'],'end':e['end_seconds']}
        for name in records:
            overlap=[r for r in records[name] if r['end']>row['start'] and r['start']<row['end']]
            row[name]={'overlap_windows':len(overlap),'maximum_scores':{k:max((r['scores'].get(k,0) for r in overlap),default=0) for k in labels}}
        summary.append(row)
    out=ROOT/'outputs/ast_perception';out.mkdir(parents=True,exist_ok=True)
    (out/'demo_results.json').write_text(json.dumps({'summary':summary,'windows':records},indent=2),encoding='utf-8')
    print(json.dumps(summary,indent=2))


if __name__=='__main__':main()
