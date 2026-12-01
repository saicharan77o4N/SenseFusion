import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
import wave

from src.acquisition.environment_pipeline import EnvironmentalObservation
from src.acquisition.mission_pipeline import MissionPipeline
from src.acquisition.replay_engine import MultimodalObservation


class MissionPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.audio = Path(self.temp.name) / "audio.wav"
        with wave.open(str(self.audio), "wb") as output:
            output.setparams((1, 2, 8, 0, "NONE", "not compressed"))
            output.writeframes(b"\x00\x00" * 16)

    def test_integration_freshness_and_cleanup(self):
        environment = MagicMock()
        readings = [EnvironmentalObservation(MultimodalObservation(t, {}), None, None, None, None, "unavailable", "unavailable")
                    for t in (-0.1, 1, 1.1, 1.5, 3)]
        environment.read.side_effect = readings + [None]
        with MissionPipeline(environment, self.audio, max_age=0.2, provenance={"data_source": "simulated"}) as pipeline:
            observations = [pipeline.read() for _ in readings]
            self.assertIsNone(pipeline.read())
            self.assertIsNone(pipeline.read())
        self.assertEqual([o.audio_state for o in observations], ["unavailable", "new", "previous", "new", "stale"])
        self.assertEqual([o.audio_is_new for o in observations], [False, True, False, True, True])
        self.assertIs(observations[2].environment, readings[2])
        self.assertEqual(observations[1].audio.provenance["data_source"], "simulated")
        environment.close.assert_called_once()

    def test_cleanup_on_initialization_and_runtime_failure(self):
        environment = MagicMock()
        with self.assertRaises(FileNotFoundError):
            MissionPipeline(environment, self.audio.parent / "missing.wav")
        environment.close.assert_called_once()
        environment = MagicMock()
        environment.read.side_effect = RuntimeError("failure")
        pipeline = MissionPipeline(environment, self.audio)
        with self.assertRaises(RuntimeError):
            pipeline.read()
        self.assertTrue(pipeline.audio_sensor._closed)
        environment.close.assert_called_once()

    def test_does_not_read_event_annotations(self):
        environment = MagicMock()
        environment.read.return_value = None
        with patch("pathlib.Path.read_text", side_effect=AssertionError("unexpected annotation read")):
            with MissionPipeline(environment, self.audio) as pipeline:
                self.assertIsNone(pipeline.read())


if __name__ == "__main__":
    unittest.main()
