"""Explore YAMNet scores under controlled interference; no production changes."""
from collections import Counter, deque
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.acquisition.audio_sensor import AudioSelection, AudioWindow
from src.acquisition.simulate_audio import read_audio
from src.perception.audio_detector import AudioDetector

SOURCE = ROOT / 'data/audio/sources/esc50'
ENGINE = SOURCE / 'engine/1-18527-A-44.wav'
CATEGORIES = {'coughing': ('Cough',), 'crackling_fire': ('Fire', 'Crackle'),
              'glass_breaking': ('Glass', 'Shatter', 'Breaking')}
SNRS = (-10, -5, 0, 5, 10, 20)
THRESHOLDS = (.10, .15, .20, .30)
RATE, WINDOW, HOP = 16000, 16000, 8000


def rms(samples):
    return float(np.sqrt(np.mean(np.asarray(samples, dtype=np.float64)**2)))


def infer(detector, samples, identity, labels):
    """Return raw mapped scores, top class and causal 3-window averages."""
    indices = [detector.labels.index(label) for label in labels]
    history = deque(maxlen=3)
    rows = []
    for start in range(0, len(samples)-WINDOW+1, HOP):
        audio = np.ascontiguousarray(samples[start:start+WINDOW], dtype=np.float32)
        window = AudioWindow(identity, f'{identity}|{start}', start/RATE, (start+WINDOW)/RATE,
                             RATE, audio, {'data_source': 'experimental synthetic mixture'}, 0.0)
        result = detector.process(AudioSelection(window, 0.0, 'new', True))
        if result.status != 'success':
            raise RuntimeError(f'{identity}: {result.status}: {result.error}')
        scores = np.asarray(result.raw_scores, dtype=np.float32)
        selected = scores[indices]
        history.append(selected)
        mean = np.mean(np.stack(history), axis=0)
        top = int(np.argmax(scores))
        rows.append({'start':result.model_input_start_seconds, 'end':result.source_end_seconds,
                     'scores':{label:float(score) for label,score in zip(labels,selected)},
                     'causal_mean_scores':{label:float(score) for label,score in zip(labels,mean)},
                     'aggregate_samples':len(history), 'top_label':detector.labels[top],
                     'top_score':float(scores[top]), 'latency_ms':result.latency_ms})
    return rows


def summary(rows, field, threshold):
    return sum(any(score >= threshold for score in row[field].values()) for row in rows)


def main():
    detector = AudioDetector()
    engine = read_audio(str(ENGINE), RATE)
    np.clip(engine, -1, 1, out=engine)
    runs = []
    for category, labels in CATEGORIES.items():
        paths = sorted((SOURCE / category).glob('*.wav'))
        if len(paths) != 3:
            raise ValueError(f'Expected three sources for {category}, found {len(paths)}')
        for path in paths:
            event = read_audio(str(path), RATE)
            overshoot = int(np.count_nonzero(np.abs(event) > 1))
            np.clip(event, -1, 1, out=event)
            background = np.resize(engine, len(event))
            signal_rms, background_rms = rms(event), rms(background)
            if not signal_rms or not background_rms:
                raise ValueError('Cannot define SNR for silent source')
            for snr in ('clean', *SNRS):
                noise_scale = 0.0 if snr == 'clean' else signal_rms / background_rms * (10 ** (-snr/20))
                noise = background * noise_scale
                mix = event + noise
                # A common gain for both components preserves the requested SNR.
                peak = max(float(np.max(np.abs(mix))), float(np.max(np.abs(noise))), 1.0)
                gain = 1.0 / peak
                mixture = np.asarray(mix * gain, dtype=np.float32)
                control = np.asarray(noise * gain, dtype=np.float32)
                identity = f'{category}/{path.name}/{snr}'
                rows = infer(detector, mixture, identity+'/event', labels)
                controls = infer(detector, control, identity+'/background', labels) if snr != 'clean' else []
                runs.append({'category':category, 'source':str(path.relative_to(ROOT)), 'snr_db':snr,
                             'source_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
                             'resampling_overshoot_samples_clipped':overshoot,
                             'event_rms_before_gain':signal_rms, 'engine_rms_before_gain':background_rms,
                             'noise_scale':noise_scale, 'common_gain':gain,
                             'measured_snr_db':None if snr == 'clean' else 20*np.log10(rms(event*gain)/rms(noise*gain)),
                             'windows':rows, 'background_only_windows':controls})
    summaries = {}
    for category in CATEGORIES:
        summaries[category] = {}
        for snr in ('clean', *SNRS):
            group = [r for r in runs if r['category']==category and r['snr_db']==snr]
            entries = {}
            for threshold in THRESHOLDS:
                metrics = {}
                for method, field in (('individual','scores'), ('causal_mean','causal_mean_scores')):
                    metrics[method] = {'clips_with_hit':sum(summary(r['windows'],field,threshold)>0 for r in group),
                        'clips':len(group), 'event_windows_with_hit':sum(summary(r['windows'],field,threshold) for r in group),
                        'event_windows':sum(len(r['windows']) for r in group),
                        'background_windows_with_hit':sum(summary(r['background_only_windows'],field,threshold) for r in group),
                        'background_windows':sum(len(r['background_only_windows']) for r in group)}
                entries[str(threshold)] = metrics
            summaries[category][str(snr)] = entries
    previous_path = ROOT/'outputs/audio_perception/results.json'
    # Refresh prior comparison rather than trusting a possibly stale result file.
    # The existing evaluator opens annotations only after its mission inference.
    from scripts.evaluate_audio_detection import main as evaluate_mission
    evaluate_mission()
    previous = json.loads(previous_path.read_text(encoding='utf-8'))
    prior = []
    if previous:
        for item in previous['mission_events']:
            matching = [w for w in previous['mission_windows'] if w['end'] > item['start'] and w['start'] < item['end']]
            prior.append({'event':item, 'top1_counts':dict(Counter(w['top5'][0]['label'] for w in matching))})
    result = {'model_sha256':detector.config['model_sha256'], 'engine_source':str(ENGINE.relative_to(ROOT)),
              'engine_sha256':hashlib.sha256(ENGINE.read_bytes()).hexdigest(),
              'method':{'mix':'SNR from whole-clip RMS after 16 kHz resampling and source clipping; one common peak gain prevents clipping',
                        'background_only':'same scaled engine component as corresponding event mixture',
                        'aggregation':'per-class mean of current and up to two previous windows; partial startup windows included',
                        'hop_seconds':.5, 'model_input_seconds':.975, 'thresholds':THRESHOLDS,
                        'warning':'Exploratory comparison; three examples per category, one engine source, overlapping dependent windows; scores not calibrated.'},
              'summary':summaries, 'prior_mission':prior, 'runs':runs}
    dest=ROOT/'outputs/audio_robustness'; dest.mkdir(parents=True, exist_ok=True)
    (dest/'results.json').write_text(json.dumps(result,indent=2), encoding='utf-8')
    print(f'Completed {len(runs)} event conditions; details: {dest / "results.json"}')
    for category, by_snr in summaries.items():
        print(category, {snr:entry['0.2']['individual']['clips_with_hit'] for snr,entry in by_snr.items()})


if __name__ == '__main__': main()
