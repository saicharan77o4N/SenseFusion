import tempfile
import unittest
from pathlib import Path
import wave

import numpy as np

from src.acquisition.audio_sensor import AudioSensor


def make_wav(path, samples, rate=8, channels=1, width=2):
    with wave.open(str(path), "wb") as output:
        output.setnchannels(channels)
        output.setsampwidth(width)
        output.setframerate(rate)
        output.writeframes(samples)


class AudioSensorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "test.wav"
        self.values = np.arange(24, dtype="<i2") * 1000
        make_wav(self.path, self.values.tobytes())

    def test_causal_overlap_freshness_and_end(self):
        with AudioSensor(self.path, provenance={"data_source": "simulated"}, max_age=0.3) as sensor:
            self.assertEqual(sensor.read_at(-1).state, "unavailable")
            self.assertIsNone(sensor.read_at(0.999).window)
            a = sensor.read_at(1)
            self.assertEqual(a.state, "new")
            self.assertEqual((a.window.start_timestamp, a.window.end_timestamp), (0, 1))
            self.assertEqual(a.window.samples.dtype, np.float32)
            np.testing.assert_allclose(a.window.samples, self.values[:8] / 32768)
            self.assertEqual(a.window.provenance["data_source"], "simulated")
            self.assertFalse(a.window.samples.flags.writeable)
            b = sensor.read_at(1.1)
            self.assertEqual(b.state, "previous")
            self.assertEqual(a.window.window_id, b.window.window_id)
            self.assertFalse(b.is_new)
            c = sensor.read_at(1.5)
            np.testing.assert_array_equal(a.window.samples[4:], c.window.samples[:4])
            self.assertNotEqual(a.window.window_id, c.window.window_id)
            self.assertTrue(c.is_new)
            last = sensor.read_at(3)
            self.assertEqual(last.window.end_timestamp, 3)
            self.assertEqual(sensor.read_at(4).state, "stale")
            with self.assertRaises(ValueError):
                sensor.read_at(3)

    def test_offset_and_incomplete_end(self):
        with AudioSensor(self.path, window_duration=1, hop_duration=0.75, timeline_offset=-0.5) as sensor:
            self.assertIsNone(sensor.read_at(0.49).window)
            first = sensor.read_at(0.5)
            self.assertEqual(first.window.end_timestamp, 1)
            self.assertEqual(first.window.mission_end_timestamp, 0.5)
            last = sensor.read_at(10)
            self.assertEqual(last.window.start_timestamp, 1.5)
            self.assertEqual(last.window.end_timestamp, 2.5)

    def test_invalid_config_and_format(self):
        for kwargs in ({"window_duration": 0}, {"hop_duration": 0.1}, {"max_age": -1}, {"timeline_offset": float("nan")}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                AudioSensor(self.path, **kwargs)
        bad = self.path.parent / "bad.wav"
        make_wav(bad, b"\x00" * 8, width=1)
        with self.assertRaises(ValueError):
            AudioSensor(bad)

    def test_truncated_data_detected_during_read(self):
        data = self.path.read_bytes()
        self.path.write_bytes(data[:-4])
        with AudioSensor(self.path) as sensor:
            with self.assertRaisesRegex(ValueError, "Truncated"):
                sensor.read_at(3)

    def test_stereo_and_nonoverlapping(self):
        stereo = np.tile(np.array([16384, -16384], dtype="<i2"), 24)
        make_wav(self.path, stereo.tobytes(), channels=2)
        with AudioSensor(self.path, window_duration=0.5, hop_duration=1) as sensor:
            selection = sensor.read_at(1.5)
            self.assertEqual(selection.window.start_timestamp, 1)
            self.assertTrue(np.all(selection.window.samples == 0))


if __name__ == "__main__":
    unittest.main()
