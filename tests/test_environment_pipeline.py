import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from src.acquisition.environment_pipeline import EnvironmentPipeline
from src.acquisition.replay_engine import MultimodalObservation


class EnvironmentPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.gas = root / "gas.csv"
        self.temperature = root / "temperature.csv"
        self.gas.write_text("timestamp_seconds,co_ppm,h2s_ppm,oxygen_percent,data_source,scenario,random_seed\n"
                            "0,1,2,20,simulated,mission,42\n2,3,4,19,simulated,mission,42\n", encoding="utf-8")
        self.temperature.write_text("timestamp_seconds,temperature_c,data_source,scenario,random_seed\n"
                                    "1,20,simulated,mission,42\n4,30,simulated,mission,42\n", encoding="utf-8")

    def test_independent_streams_negative_time_and_end(self):
        video = MagicMock()
        video.read.side_effect = [MultimodalObservation(t, {}) for t in (-0.1, 0, 1.5, 3, 4)] + [None]
        with EnvironmentPipeline(video, self.gas, self.temperature, gas_max_age=0.75, temperature_max_age=2) as pipeline:
            observations = [pipeline.read() for _ in range(5)]
            self.assertIsNone(pipeline.read())
            self.assertIsNone(pipeline.read())
        self.assertEqual(observations[0].gas_state, "unavailable")
        self.assertEqual(observations[1].gas_state, "current")
        self.assertEqual(observations[1].temperature_state, "unavailable")
        self.assertEqual(observations[2].gas_state, "stale")
        self.assertEqual(observations[2].temperature_age_seconds, 0.5)
        self.assertEqual(observations[3].gas.timestamp_seconds, 2)
        self.assertEqual(observations[3].gas_state, "stale")
        self.assertEqual(observations[4].temperature.measurements["temperature_c"], 30)
        self.assertEqual(observations[4].temperature.provenance["data_source"], "simulated")
        video.close.assert_called_once()

    def test_initialization_and_read_failure_cleanup(self):
        video = MagicMock()
        with self.assertRaises(FileNotFoundError):
            EnvironmentPipeline(video, self.gas, self.temperature.parent / "missing.csv")
        video.close.assert_called_once()
        video = MagicMock()
        video.read.side_effect = RuntimeError("video failed")
        pipeline = EnvironmentPipeline(video, self.gas, self.temperature)
        with self.assertRaises(RuntimeError):
            pipeline.read()
        self.assertTrue(pipeline._gas._file.closed)
        self.assertTrue(pipeline._temperature._file.closed)
        video.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
