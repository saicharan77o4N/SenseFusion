"""Create simulated mission audio and separate ground-truth event annotations.

Inputs are uncompressed 16-bit PCM WAV files. Timestamps and events are
synthetic; they do not describe the real video or its recorded sound.
"""

import argparse
from dataclasses import asdict, dataclass, field
import json
import math
from pathlib import Path
from typing import Dict, List, Optional
import wave

import numpy as np


@dataclass
class AudioEvent:
    """An event on the synthetic mission timeline, with linear gain."""

    label: str
    source: str
    start: float
    duration: float
    gain: float = 1.0
    loop: bool = False
    attribution: Dict = field(default_factory=dict)


def read_audio(path: str, output_rate: int) -> np.ndarray:
    """Read PCM16 WAV, downmix to mono, and resample with anti-aliasing."""
    with wave.open(str(path), "rb") as source:
        rate, channels = source.getframerate(), source.getnchannels()
        if source.getsampwidth() != 2 or source.getcomptype() != "NONE" or channels < 1 or rate < 1:
            raise ValueError(f"Expected uncompressed 16-bit PCM WAV: {path}")
        count = source.getnframes()
        raw = source.readframes(count)
        if count == 0 or len(raw) != count * channels * 2:
            raise ValueError(f"Empty or truncated WAV: {path}")
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32).reshape(-1, channels).mean(axis=1) / 32768.0
    if rate == output_rate:
        return samples
    if output_rate < rate:
        # Windowed-sinc low-pass filter suppresses frequencies above the new
        # Nyquist limit before linear interpolation and decimation.
        cutoff = 0.45 * output_rate / rate
        half = max(80, math.ceil(16 * rate / output_rate))
        n = np.arange(-half, half + 1)
        kernel = 2 * cutoff * np.sinc(2 * cutoff * n) * np.hamming(len(n))
        kernel /= kernel.sum()
        padded = np.pad(samples, (half, half), mode="edge")
        samples = np.convolve(padded, kernel, mode="valid").astype(np.float32)
    length = max(1, round(len(samples) * output_rate / rate))
    positions = np.arange(length, dtype=np.float64) * rate / output_rate
    return np.interp(positions, np.arange(len(samples)), samples).astype(np.float32)


def _loop_with_crossfade(audio: np.ndarray, count: int, rate: int) -> np.ndarray:
    """Repeat a clip, crossfading successive copies at their boundaries."""
    if len(audio) < 2:
        return np.full(count, audio[0], dtype=np.float32)
    overlap = min(int(rate * 0.1), len(audio) // 2)
    if overlap == 0:
        return np.resize(audio, count)
    result = np.empty(count, dtype=np.float32)
    first = min(count, len(audio))
    result[:first] = audio[:first]
    end = first
    fade = np.linspace(0, 1, overlap, dtype=np.float32)
    while end < count:
        start = end - overlap
        blend = min(overlap, count - start)
        result[start:start + blend] = result[start:start + blend] * (1 - fade[:blend]) + audio[:blend] * fade[:blend]
        take = min(len(audio) - overlap, count - end)
        result[end:end + take] = audio[overlap:overlap + take]
        end += take
    return result


def generate_audio(events: List[AudioEvent], *, duration: float = 186.0, sample_rate: int = 16000,
                   seed: int = 42) -> tuple:
    """Mix scheduled clips into float32 audio and return audio plus annotations.

    Non-looping events end at the source's end or the requested duration,
    whichever comes first. Applied global gain prevents clipping.
    """
    if not math.isfinite(duration) or duration <= 0 or not isinstance(sample_rate, int) or sample_rate <= 0:
        raise ValueError("Duration and sample rate must be positive")
    if not isinstance(seed, int) or seed < 0:
        raise ValueError("Seed must be a non-negative integer")
    total = round(duration * sample_rate)
    if total < 1:
        raise ValueError("Duration is shorter than one output sample")
    mix = np.zeros(total, dtype=np.float32)
    cache = {}
    annotations = []
    for event in events:
        if not event.label or not event.source or not all(math.isfinite(x) for x in (event.start, event.duration, event.gain)) or event.start < 0 or event.start >= duration or event.duration <= 0 or event.gain < 0:
            raise ValueError("Invalid event schedule or gain")
        if event.source not in cache:
            cache[event.source] = read_audio(event.source, sample_rate)
        source = cache[event.source]
        start = round(event.start * sample_rate)
        desired = min(round(event.duration * sample_rate), total - start)
        if desired <= 0:
            raise ValueError("Event is shorter than one output sample")
        segment = _loop_with_crossfade(source, desired, sample_rate) if event.loop else source[:desired].copy()
        # Fade event boundaries to avoid hard cuts, including truncated clips.
        fade_length = min(round(0.02 * sample_rate), len(segment) // 2)
        if fade_length:
            ramp = np.linspace(0, 1, fade_length, dtype=np.float32)
            segment[:fade_length] *= ramp
            segment[-fade_length:] *= ramp[::-1]
        mix[start:start + len(segment)] += segment * event.gain
        annotations.append({"label": event.label, "start_seconds": start / sample_rate,
                            "end_seconds": (start + len(segment)) / sample_rate,
                            "source_file": event.source, "gain": event.gain,
                            "loop": event.loop, "attribution": event.attribution})
    peak = float(np.max(np.abs(mix)))
    global_gain = min(1.0, 0.98 / peak) if peak else 1.0
    mix *= global_gain
    return mix, {"provenance": "simulated mission audio; not recorded from the video",
                 "annotations": "synthetic ground truth; keep separate from inference inputs",
                 "duration_seconds": total / sample_rate, "sample_rate_hz": sample_rate,
                 "random_seed": seed, "global_gain": global_gain, "events": annotations}


def default_events(manifest_path: str, duration: float, seed: int,
                   speech_path: Optional[str] = None) -> List[AudioEvent]:
    """Build an illustrative schedule, selecting ESC-50 sources with a seed."""
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    rng = np.random.default_rng(seed)
    def event(label, start_fraction, length_fraction, gain, loop=False):
        choices = [sample for sample in manifest["samples"] if sample["original_label"] == label]
        if not choices:
            raise ValueError(f"No source recordings for {label}")
        chosen = choices[int(rng.integers(len(choices)))]
        credit = {key: chosen.get(key) for key in ("source_url", "original_recording_url", "creator", "original_attribution", "original_clip_license", "esc10")}
        credit.update({"dataset": manifest["dataset"], "dataset_license": manifest["dataset_license"],
                       "dataset_citation": manifest["dataset_citation"], "license_url": manifest["license_url"]})
        return AudioEvent(label, chosen["path"], start_fraction * duration, length_fraction * duration, gain, loop, credit)
    schedule = [("engine", 0, 1, 0.18, True), ("crackling_fire", 0.12, 0.7, 0.30, True),
                ("siren", 0.25, 0.06, 0.5, False), ("coughing", 0.40, 0.06, 0.7, False),
                ("glass_breaking", 0.52, 0.06, 0.65, False), ("siren", 0.68, 0.06, 0.45, False),
                ("coughing", 0.73, 0.06, 0.7, False)]
    events = [event(*item) for item in schedule]
    if speech_path:
        events.append(AudioEvent("external_speech_or_distress", speech_path, duration * 0.58,
                                 duration * 0.1, 0.7, False,
                                 {"source": "user supplied", "license": "not provided"}))
    return events


def write_outputs(audio: np.ndarray, metadata: dict, audio_path: str, events_path: str, events: List[AudioEvent]) -> None:
    """Write mono PCM16 output and a separate JSON ground-truth manifest."""
    output = Path(audio_path)
    annotations = Path(events_path)
    protected = {Path(event.source).resolve() for event in events}
    if output.resolve() == annotations.resolve() or output.resolve() in protected or annotations.resolve() in protected:
        raise ValueError("Output paths must differ from each other and all source files")
    output.parent.mkdir(parents=True, exist_ok=True)
    annotations.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.rint(np.clip(audio, -1, 1) * 32767).astype("<i2")
    with wave.open(str(output), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(metadata["sample_rate_hz"])
        target.writeframes(pcm.tobytes())
    annotations.write_text(json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate simulated mission audio and ground truth")
    parser.add_argument("--duration", type=float, default=186.0)
    parser.add_argument("--sample-rate", type=int, default=16000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--source-manifest", default="data/audio/sources/esc50/manifest.json")
    parser.add_argument("--speech", help="Optional user-supplied PCM16 WAV")
    parser.add_argument("--output", default="data/audio/fire_scene_01.wav")
    parser.add_argument("--events-output", default="data/audio/fire_scene_01_events.json")
    parser.add_argument("--schedule", help="Optional JSON list of AudioEvent objects")
    args = parser.parse_args()
    if args.schedule:
        events = [AudioEvent(**item) for item in json.loads(Path(args.schedule).read_text(encoding="utf-8"))]
        if args.speech:
            parser.error("Add speech to the custom schedule instead of using --speech")
    else:
        events = default_events(args.source_manifest, args.duration, args.seed, args.speech)
    audio, metadata = generate_audio(events, duration=args.duration, sample_rate=args.sample_rate, seed=args.seed)
    write_outputs(audio, metadata, args.output, args.events_output, events)
    print(f"Wrote {len(audio) / args.sample_rate:.3f}s of simulated audio and {len(events)} event annotations")


if __name__ == "__main__":
    main()
