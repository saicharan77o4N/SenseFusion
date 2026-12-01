"""Tests for simulated mission audio generation."""

import json
import tempfile
import unittest
from pathlib import Path
import wave

import numpy as np

from src.acquisition.simulate_audio import AudioEvent, generate_audio, read_audio, write_outputs


class AudioSimulationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source.wav"
        self.make_source(self.source, 440, 8000)

    def make_source(self, path, frequency, rate):
        t = np.arange(rate) / rate
        samples = (np.sin(2 * np.pi * frequency * t) * 30000).astype("<i2")
        with wave.open(str(path), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(rate)
            output.writeframes(samples.tobytes())

    def test_duration_schedule_provenance_and_clipping(self):
        events = [AudioEvent("engine", str(self.source), 0, 3, 3, True, {"creator": "tester"}),
                  AudioEvent("coughing", str(self.source), 1, 2, 3, False, {"license": "test"})]
        audio, manifest = generate_audio(events, duration=3, sample_rate=16000, seed=7)
        self.assertEqual(len(audio), 48000)
        self.assertLessEqual(np.max(np.abs(audio)), 0.981)
        self.assertLess(manifest["global_gain"], 1)
        self.assertEqual(manifest["events"][1]["start_seconds"], 1)
        self.assertEqual(manifest["events"][1]["end_seconds"], 2)
        self.assertEqual(manifest["events"][0]["attribution"]["creator"], "tester")
        self.assertIn("simulated", manifest["provenance"])
        wav, metadata = self.root / "output.wav", self.root / "events.json"
        write_outputs(audio, manifest, str(wav), str(metadata), events)
        with wave.open(str(wav), "rb") as result:
            self.assertEqual((result.getframerate(), result.getnchannels(), result.getnframes()), (16000, 1, 48000))
        self.assertEqual(json.loads(metadata.read_text())["random_seed"], 7)
        with self.assertRaises(ValueError):
            write_outputs(audio, manifest, str(self.source), str(metadata), events)

    def test_reproducibility_and_invalid_event(self):
        events = [AudioEvent("fire", str(self.source), 0.2, 1, 0.5)]
        a, metadata = generate_audio(events, duration=2, sample_rate=8000, seed=42)
        b, other = generate_audio(events, duration=2, sample_rate=8000, seed=42)
        np.testing.assert_array_equal(a, b)
        self.assertEqual(metadata, other)
        self.assertTrue(np.all(a[:1600] == 0))
        with self.assertRaises(ValueError):
            generate_audio([AudioEvent("bad", str(self.source), -1, 1)], duration=2)

    def test_downsampling_suppresses_aliasing(self):
        high = self.root / "high.wav"
        self.make_source(high, 12000, 48000)
        filtered = read_audio(str(high), 16000)
        self.assertEqual(len(filtered), 16000)
        self.assertLess(float(np.sqrt(np.mean(filtered[100:-100] ** 2))), 0.02)

    def test_loop_crossfade_avoids_discontinuity(self):
        from src.acquisition.simulate_audio import _loop_with_crossfade
        source = np.linspace(-1, 1, 1000, dtype=np.float32)
        looped = _loop_with_crossfade(source, 2500, 1000)
        self.assertLess(float(np.max(np.abs(np.diff(looped)))), 0.03)


if __name__ == "__main__":
    unittest.main()
