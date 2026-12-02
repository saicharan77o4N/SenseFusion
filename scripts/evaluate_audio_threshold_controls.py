"""Inspect YAMNet scores on additional background and speech controls."""
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.acquisition.audio_sensor import AudioSelection, AudioWindow
from src.acquisition.simulate_audio import read_audio
from src.perception.audio_detector import AudioDetector


def main():
    detector = AudioDetector()
    files = sorted((ROOT / 'data/audio/sources/itu_aris').glob('background_*.wav'))
    files += sorted((ROOT / 'data/audio/sources/esc50/engine').glob('*.wav'))
    files += sorted((ROOT / 'data/audio/sources/commons').glob('*Speech*wav'))
    labels = ('Cough', 'Fire', 'Crackle', 'Engine', 'Vehicle')
    rows = []
    for path in files:
        samples = read_audio(str(path), 16000)
        np.clip(samples, -1, 1, out=samples)
        scores = []
        for index in range(len(samples) // 16000):
            window = AudioWindow(str(path), str(index), index, index + 1, 16000,
                                 samples[index * 16000:(index + 1) * 16000], {}, 0)
            result = detector.process(AudioSelection(window, 0, 'new', True))
            if result.status != 'success':
                raise RuntimeError(result.error)
            scores.append({label: result.raw_scores[detector.labels.index(label)] for label in labels})
        rows.append({'source': str(path.relative_to(ROOT)), 'windows': len(scores),
                     'maxima': {label: max((s[label] for s in scores), default=0) for label in labels},
                     'threshold_counts': {str(t): {label: sum(s[label] >= t for s in scores)
                         for label in labels} for t in (0.1, 0.15, 0.2, 0.3)}})
    out = ROOT / 'outputs/audio_enhancements/threshold_controls.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, indent=2), encoding='utf-8')
    print(json.dumps(rows, indent=2))


if __name__ == '__main__':
    main()
