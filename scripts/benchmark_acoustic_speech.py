"""Measure combined model work on a short staged recording."""
import json
from pathlib import Path
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.evaluate_acoustic_perception import process_memory
from src.acquisition.audio_sensor import AudioSensor
from src.perception.acoustic_speech import AcousticSpeechPerception


def main():
    before = process_memory()
    pipeline = AcousticSpeechPerception()
    if pipeline.speech is None or any(v is None for v in pipeline.acoustic.detectors.values()):
        raise RuntimeError('A model failed to load')
    loaded = process_memory()
    path = ROOT / 'data/audio/staged_speech_demo.wav'
    timings, speech_timings, errors = [], [], []
    with AudioSensor(path, 'yam', window_duration=1, hop_duration=.5) as y, \
         AudioSensor(path, 'ast', window_duration=5, hop_duration=1) as a, \
         AudioSensor(path, 'speech', window_duration=5, hop_duration=1) as s:
        for i in range(10, 61):
            now = i / 2
            started = time.perf_counter()
            result = pipeline.process(now, y.read_at(now), a.read_at(now), s.read_at(now))
            elapsed = (time.perf_counter() - started) * 1000
            timings.append(elapsed)
            if result.speech.latency_ms is not None:
                speech_timings.append(elapsed)
            if result.speech.status == 'error':
                errors.append(result.speech.error)
    output = {'observations': len(timings), 'speech_attempts': len(speech_timings),
              'speech_errors': errors, 'combined_median_ms': statistics.median(timings),
              'combined_with_speech_median_ms': statistics.median(speech_timings),
              'before': before, 'loaded': loaded, 'after': process_memory(),
              'note': 'Process working set is approximate and includes all libraries; synchronous timings on one machine.'}
    out = ROOT / 'outputs/speech_perception/combined_benchmark.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(output, indent=2), encoding='utf-8')
    print(json.dumps(output, indent=2))


if __name__ == '__main__':
    main()
