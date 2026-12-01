"""Replay pairing and pacing tests with small synthetic sensor streams."""

import unittest
from unittest.mock import patch

import numpy as np

from src.acquisition.replay_engine import ReplayEngine
from src.acquisition.video_sensor import SensorFrame


class FakeSensor:
    def __init__(self, sensor_id, timestamps):
        self.sensor_id = sensor_id
        self.frames = iter(SensorFrame(sensor_id, i, timestamp, np.zeros((1, 1)))
                           for i, timestamp in enumerate(timestamps))
        self.closed = False

    def read(self):
        return next(self.frames, None)

    def close(self):
        self.closed = True


class ReplayTests(unittest.TestCase):
    def test_different_rates_lengths_and_end(self):
        a = FakeSensor("a", [0, 0.1, 0.2, 0.3])
        b = FakeSensor("b", [0, 0.2])
        with ReplayEngine([a, b], tolerance=0.001) as engine:
            observations = [engine.read() for _ in range(4)]
            self.assertIsNone(engine.read())
            self.assertIsNone(engine.read())
        self.assertEqual([round(o.timestamp_seconds, 2) for o in observations], [0, 0.1, 0.2, 0.3])
        self.assertEqual([o.frames["b"] is not None for o in observations], [True, False, True, False])
        self.assertEqual([o.frames["a"].frame_index for o in observations], [0, 1, 2, 3])
        self.assertTrue(a.closed and b.closed)

    def test_offsets_and_tolerance(self):
        a = FakeSensor("a", [0, 1])
        b = FakeSensor("b", [0.1, 1.12])
        with ReplayEngine([a, b], offsets={"b": -0.1}, tolerance=0.03) as engine:
            first, second = engine.read(), engine.read()
            self.assertIsNotNone(first.frames["b"])
            self.assertIsNotNone(second.frames["b"])
            self.assertEqual(second.frames["b"].timestamp_seconds, 1.12)
            self.assertIsNone(engine.read())

    def test_unmatched_and_empty_stream(self):
        with ReplayEngine([FakeSensor("a", [0]), FakeSensor("b", [0.2]),
                           FakeSensor("empty", [])], tolerance=0.05) as engine:
            first, second = engine.read(), engine.read()
            self.assertIsNone(first.frames["b"])
            self.assertIsNone(first.frames["empty"])
            self.assertIsNone(second.frames["a"])
            self.assertIsNone(engine.read())

    def test_real_time_speed(self):
        with patch("src.acquisition.replay_engine.time.monotonic", side_effect=[100, 100, 100.1]), \
             patch("src.acquisition.replay_engine.time.sleep") as sleep:
            with ReplayEngine([FakeSensor("a", [0, 1])], real_time=True, playback_speed=2) as engine:
                engine.read()
                engine.read()
            sleep.assert_called_once()
            self.assertAlmostEqual(sleep.call_args.args[0], 0.4)

    def test_invalid_configuration(self):
        for kwargs in ({"tolerance": -1}, {"playback_speed": 0}, {"offsets": {"other": 1}}):
            with self.assertRaises(ValueError):
                ReplayEngine([FakeSensor("a", [])], **kwargs)
        with self.assertRaises(ValueError):
            ReplayEngine([FakeSensor("a", []), FakeSensor("a", [])])


if __name__ == "__main__":
    unittest.main()
