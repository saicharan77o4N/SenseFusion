"""Headless tests for acquisition preview rendering and controls."""

import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from src.acquisition.preview import compose_observation, fit_frame, render_panel, run_preview
from src.acquisition.replay_engine import MultimodalObservation
from src.acquisition.video_sensor import SensorFrame


class PreviewTests(unittest.TestCase):
    def test_aspect_ratio_and_padding(self):
        wide = np.full((50, 100, 3), 255, dtype=np.uint8)
        result = fit_frame(wide, (200, 200))
        self.assertEqual(result.shape, (200, 200, 3))
        self.assertTrue(np.all(result[:50] == 0))
        self.assertTrue(np.all(result[50:150] == 255))
        self.assertTrue(np.all(result[150:] == 0))
        tall = fit_frame(np.full((100, 50), 255, np.uint8), (200, 200))
        self.assertTrue(np.all(tall[:, :50] == 0))
        self.assertTrue(np.all(tall[:, 50:150] == 255))

    def test_composition_and_missing_frame(self):
        frame = SensorFrame("rgb", 7, 0.7, np.full((20, 40, 3), 150, np.uint8))
        observation = MultimodalObservation(0.7, {"rgb": frame, "thermal": None})
        image = compose_observation(observation, thermal_offset=-0.2, mode="automatic",
                                    status="uncertain", cache_hit=False, speed=1)
        self.assertEqual(image.shape, (521, 1280, 3))
        self.assertTrue(np.any(image[75:435, :640]))
        self.assertFalse(np.any(image[75:435, 640:]))
        with patch("src.acquisition.preview._text") as text:
            render_panel("thermal", None, 0.0)
            self.assertIn("Frame unavailable", [call.args[1] for call in text.call_args_list])

    def test_controls_and_cleanup_on_quit(self):
        pipeline = MagicMock()
        pipeline.applied_offset = 0
        pipeline.synchronization_mode = "disabled"
        pipeline.synchronization_status = "disabled"
        pipeline.cache_hit = False
        observations = [MultimodalObservation(i, {"rgb": None, "thermal": None}) for i in range(3)]
        pipeline.read.side_effect = observations
        with patch("src.acquisition.preview.cv2.namedWindow"), patch("src.acquisition.preview.cv2.imshow") as show, \
             patch("src.acquisition.preview.cv2.destroyWindow") as destroy, \
             patch("src.acquisition.preview.cv2.getWindowProperty", return_value=1), \
             patch("src.acquisition.preview.cv2.waitKey", side_effect=[ord(" "), ord("n"), ord("q")]):
            run_preview(pipeline, 1)
        self.assertEqual(pipeline.read.call_count, 2)
        self.assertEqual(show.call_count, 2)
        destroy.assert_called_once()

    def test_cleanup_on_render_exception(self):
        pipeline = MagicMock()
        pipeline.read.return_value = MultimodalObservation(0, {})
        with patch("src.acquisition.preview.cv2.namedWindow"), \
             patch("src.acquisition.preview.cv2.destroyWindow") as destroy, \
             patch("src.acquisition.preview.compose_observation", side_effect=RuntimeError("render")):
            with self.assertRaises(RuntimeError):
                run_preview(pipeline, 1)
        destroy.assert_called_once()

    def test_resume_does_not_count_paused_time(self):
        pipeline = MagicMock()
        pipeline.applied_offset = 0
        pipeline.synchronization_mode = "disabled"
        pipeline.synchronization_status = "disabled"
        pipeline.cache_hit = False
        pipeline.read.side_effect = [MultimodalObservation(0, {}), MultimodalObservation(1, {})]
        with patch("src.acquisition.preview.cv2.namedWindow"), patch("src.acquisition.preview.cv2.imshow") as show, \
             patch("src.acquisition.preview.cv2.destroyWindow"), \
             patch("src.acquisition.preview.cv2.getWindowProperty", return_value=1), \
             patch("src.acquisition.preview.cv2.waitKey", side_effect=[-1, ord(" "), ord(" "), -1, ord("q")]), \
             patch("src.acquisition.preview.time.monotonic", side_effect=[0, 0, 100, 100, 100.1]):
            run_preview(pipeline, 1)
        self.assertEqual(show.call_count, 1)


if __name__ == "__main__":
    unittest.main()
