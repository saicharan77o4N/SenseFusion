"""Exercise real recorded perception and the optional local Whisper/VAD stack."""

from collections import Counter
import json
from pathlib import Path
import time

import numpy as np

from src.acquisition.audio_sensor import AudioSelection, AudioWindow
from src.acquisition.simulate_audio import read_audio
from src.perception.speech_detector import SpeechDetector
from src.runtime import create_recorded_fire_runtime

ROOT = Path(__file__).resolve().parents[1]


def main():
    names = ("fire", "person", "ast", "yamnet")
    runtime = create_recorded_fire_runtime(include_video=True, firewatch_backend="ort_cuda")
    counts = Counter()
    fire_backends = set()
    try:
        start = runtime.start()
        if start["state"] != "running":
            raise RuntimeError(start["errors"])
        began = time.perf_counter()
        for _ in range(180):
            snapshot = runtime.poll()
            if snapshot["state"] != "running":
                raise RuntimeError(snapshot["errors"])
            for row in snapshot["current"]["observations"]:
                for name in names:
                    component = row["perception"][name]
                    counts[(name, component["status"])] += 1
                    if component["status"] == "error":
                        raise RuntimeError(f"{name}: {component['error']}")
                for detection in row["perception"]["fire"].get("detections", []):
                    fire_backends.add(detection["model_provenance"]["backend"])
        elapsed = time.perf_counter() - began
    finally:
        closed = runtime.stop()
    if closed["cleanup_uncertain"] or any(not counts[(name, "success")] for name in names) or fire_backends != {"ort_cuda"}:
        raise RuntimeError(f"Recorded candidate smoke failed: {counts}, backends={fire_backends}, close={closed}")

    samples = read_audio(str(ROOT / "data/audio/staged_speech/distress_trapped.wav"), 16000)
    np.clip(samples, -1, 1, out=samples)
    duration = len(samples) / 16000
    window = AudioWindow("bench", "staged", 0, duration, 16000, samples, {"source": "synthetic TTS"}, 0)
    speech = SpeechDetector().process(duration, AudioSelection(window, 0, "new", True), speech_hint=True)
    from faster_whisper.vad import get_vad_model
    vad = get_vad_model().session.get_providers()
    if speech.status not in ("success", "partial") or vad != ["CPUExecutionProvider"]:
        raise RuntimeError(f"Whisper smoke failed: {speech.status}: {speech.error}, VAD {vad}")
    result = {"successful_components": {name: counts[(name, "success")] for name in names},
              "ticks": snapshot["processed_ticks"], "processed_seconds": snapshot["elapsed_ns"] / 1e9,
              "wall_seconds": elapsed, "firewatch_backends": sorted(fire_backends),
              "whisper_status": speech.status, "whisper_segments": len(speech.segments), "vad_providers": vad}
    output = ROOT / "outputs/firewatch-ort132/smoke.json"
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
