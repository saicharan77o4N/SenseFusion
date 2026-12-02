"""Evaluate YAMNet on isolated ESC-50 clips and the independent synthetic mix."""
from dataclasses import asdict
import json
from pathlib import Path
import statistics
import sys
import time
import wave

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.acquisition.audio_sensor import AudioSelection, AudioSensor, AudioWindow
from src.acquisition.simulate_audio import read_audio
from src.perception.audio_detector import AudioDetector

EXPECTED = {'coughing':{'Cough'}, 'crackling_fire':{'Fire','Crackle'}, 'siren':{'Siren','Police car (siren)','Ambulance (siren)','Fire engine, fire truck (siren)'},
            'helicopter':{'Helicopter'}, 'engine':{'Engine','Aircraft engine','Light engine (high frequency)','Medium engine (mid frequency)','Heavy engine (low frequency)'}, 'glass_breaking':{'Glass','Shatter','Breaking'}}


def record(result, labels):
    if result.status != 'success': raise RuntimeError(f'{result.window_id}: {result.status} {result.error}')
    scores = np.asarray(result.raw_scores)
    top = np.argsort(scores)[-5:][::-1]
    return {'start':result.model_input_start_seconds, 'end':result.source_end_seconds,
            'latency_ms':result.latency_ms, 'predictions':[asdict(x) for x in result.predictions],
            'target_scores':{label:float(scores[labels.index(label)]) for label in set().union(*EXPECTED.values())},
            'top5': [{'label':labels[i], 'score':float(scores[i])} for i in top]}


def main():
    detector = AudioDetector()
    isolated = []
    source = ROOT / 'data/audio/sources/esc50'
    for category in sorted(EXPECTED):
        for path in sorted((source/category).glob('*.wav')):
            # Existing converter applies antialiasing; source clips are five seconds.
            samples = read_audio(str(path), 16000)
            # Sinc resampling can overshoot PCM bounds; keep model input normalized.
            overshoot_samples = int(np.count_nonzero(np.abs(samples) > 1))
            np.clip(samples, -1, 1, out=samples)
            windows = []
            # Use a new logical sensor ID for each independent source recording.
            for start in range(0, len(samples)-16000+1, 8000):
                audio = samples[start:start+16000]
                window = AudioWindow(str(path), f'{path}|{start}', start/16000, (start+16000)/16000,
                                     16000, audio, {'source':'ESC-50 isolated clip'}, 0)
                windows.append(record(detector.process(AudioSelection(window,0,'new',True)),detector.labels))
            found=sorted({p['label'] for w in windows for p in w['predictions']} & EXPECTED[category])
            isolated.append({'category':category,'file':str(path.relative_to(ROOT)),'expected_labels':sorted(EXPECTED[category]),
                             'matched_labels':found,'resampling_overshoot_samples_clipped':overshoot_samples,'windows':windows})
    mission_path=ROOT/'data/audio/fire_scene_01.wav'
    with wave.open(str(mission_path),'rb') as wav:
        duration=wav.getnframes()/wav.getframerate()
    mission=[]
    with AudioSensor(mission_path, provenance={'data_source':'simulated mission; independent of fire video'}) as sensor:
        for tick in range(int(round((duration-1)*2))+1):
            selection=sensor.read_at(1+tick*.5)
            mission.append(record(detector.process(selection),detector.labels))
    # Ground-truth event JSON is opened only after all model calls have finished.
    annotations=json.loads((ROOT/'data/audio/fire_scene_01_events.json').read_text(encoding='utf-8'))
    events=[]
    for e in annotations['events']:
        relevant=[w for w in mission if w['end'] > e['start_seconds'] and w['start'] < e['end_seconds']]
        expected=EXPECTED.get(e['label'],set())
        hits=[w for w in relevant if expected & {p['label'] for p in w['predictions']}]
        events.append({'label':e['label'],'start':e['start_seconds'],'end':e['end_seconds'],
                       'overlap_windows':len(relevant),'matched_windows':len(hits),'expected_labels':sorted(expected),
                       'max_expected_score':max((w['target_scores'][label] for w in relevant for label in expected),default=None)})
    latencies=[w['latency_ms'] for i in isolated for w in i['windows']]+[w['latency_ms'] for w in mission]
    counts={category:{'matched':sum(bool(i['matched_labels']) for i in isolated if i['category']==category),
                      'total':sum(i['category']==category for i in isolated)} for category in EXPECTED}
    output={'model_loading_ms':detector.model_loading_ms,'model_sha256':detector.config['model_sha256'],
            'warning':'Class scores are not calibrated probabilities. Synthetic audio is not evidence of events in the video.',
            'isolated_summary':counts,'isolated':isolated,'mission_windows':mission,'mission_events':events,
            'first_inference_ms':latencies[0], 'median_inference_ms':statistics.median(latencies),'p95_inference_ms':float(np.percentile(latencies,95))}
    dest=ROOT/'outputs/audio_perception'; dest.mkdir(parents=True,exist_ok=True)
    (dest/'results.json').write_text(json.dumps(output,indent=2),encoding='utf-8')
    print(json.dumps({'model_loading_ms':output['model_loading_ms'],'isolated_summary':counts,
        'mission_window_count':len(mission),'mission_events':events,'first_inference_ms':output['first_inference_ms'],'median_inference_ms':output['median_inference_ms'],
        'p95_inference_ms':output['p95_inference_ms']},indent=2))


if __name__ == '__main__': main()
