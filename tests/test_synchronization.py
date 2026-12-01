import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import numpy as np

from src.acquisition.synchronization import (SynchronizationResult, estimate_features,
                                              estimate_signals, load_result, _identity)


class SynchronizationTests(unittest.TestCase):
    def test_known_offsets_and_sampling_rates(self):
        rng = np.random.default_rng(42)
        base_t = np.arange(-2, 16, 0.01)
        values = np.convolve(rng.normal(size=len(base_t)), np.ones(25) / 25, mode="same")
        for correction in (-0.5, 0.5, 0.0):
            rt = np.arange(0, 12, 0.1)
            tt = np.arange(0, 12, 0.05)
            rv = np.interp(rt, base_t, values)
            tv = np.interp(tt + correction, base_t, values)
            result = estimate_signals(rt, rv, tt, tv, sampling_rate=10, max_offset=1)
            self.assertAlmostEqual(result.estimated_offset, correction, places=6)
            self.assertTrue(result.reliable, result.reason)

    def test_uninformative_and_overlap(self):
        t = np.arange(10) / 10
        result = estimate_signals(t, np.ones(10), t, np.ones(10), sampling_rate=10, max_offset=1)
        self.assertFalse(result.reliable)
        result = estimate_signals(t, t, t, t, sampling_rate=10, max_offset=1, min_overlap=3)
        self.assertIsNone(result.estimated_offset)

    def test_ambiguous_periodic_signal(self):
        t = np.arange(0, 10, 0.1)
        signal = np.sin(2 * np.pi * t)
        result = estimate_signals(t, signal, t, signal, sampling_rate=10, max_offset=2)
        self.assertFalse(result.reliable)
        self.assertIn("Ambiguous", result.reason)

    def test_cache_identity_and_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            rgb = Path(directory) / "rgb"; rgb.write_bytes(b"rgb")
            thermal = Path(directory) / "thermal"; thermal.write_bytes(b"thermal")
            cache = Path(directory) / "result.json"
            t = np.arange(0, 10, 0.1)
            result = estimate_signals(t, np.sin(t), t, np.sin(t), sampling_rate=10, max_offset=0)
            result.sources = {"rgb": _identity(str(rgb)), "thermal": _identity(str(thermal))}
            result.settings = {"rate": 10}
            result.save(str(cache))
            self.assertEqual(load_result(str(cache), str(rgb), str(thermal), {"rate": 10}), result)
            with self.assertRaises(ValueError):
                load_result(str(cache), str(thermal), str(rgb), {"rate": 10})
            with self.assertRaises(ValueError):
                load_result(str(cache), str(rgb), str(thermal), {"rate": 5})
            import json
            data = json.loads(cache.read_text(encoding="utf-8"))
            data["algorithm_version"] = 1
            cache.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_result(str(cache), str(rgb), str(thermal), {"rate": 10})

    def test_feature_consensus_with_real_signals(self):
        rng = np.random.default_rng(4)
        base_t = np.arange(-3, 25, 0.05)
        rt, tt = np.arange(0, 20, 0.1), np.arange(0, 20, 0.05)
        rgb, thermal = {}, {}
        for name, offset in (("difference", -0.5), ("edges", -0.5), ("flow", 1.0)):
            signal = np.convolve(rng.normal(size=len(base_t)), np.ones(7) / 7, mode="same")
            rgb[name] = np.interp(rt, base_t, signal)
            thermal[name] = np.interp(tt + offset, base_t, signal)
        result = estimate_features(rt, rgb, tt, thermal, sampling_rate=10, analysis_duration=20, max_offset=2)
        self.assertTrue(result.reliable, result.reason)
        self.assertAlmostEqual(result.estimated_offset, -0.5)
        self.assertEqual(result.windows[0]["agreeing_features"], 2)

    def test_conflicting_features_are_uncertain(self):
        t = np.arange(0, 20, 0.1)
        signals = {name: np.sin(t) for name in ("difference", "edges", "flow")}
        results = [SynchronizationResult(offset, 0.9, 0.2, 10, True, "ok", {}, {})
                   for offset in (-1.0, 0.0, 1.0)]
        with patch("src.acquisition.synchronization.estimate_signals", side_effect=results):
            result = estimate_features(t, signals, t, signals, sampling_rate=10, analysis_duration=20)
        self.assertFalse(result.reliable)
        self.assertEqual(result.windows[0]["agreeing_features"], 1)

    def test_possible_drift_and_window_outlier(self):
        t = np.arange(0, 80, 0.1)
        signals = {name: np.sin(t) for name in ("difference", "edges", "flow")}
        def run(offsets):
            results = [SynchronizationResult(offset, 0.9, 0.2, 10, True, "ok", {}, {})
                       for offset in offsets for _ in range(3)]
            with patch("src.acquisition.synchronization.estimate_signals", side_effect=results):
                return estimate_features(t, signals, t, signals, sampling_rate=10, analysis_duration=80)
        drift = run([0, 0.2, 0.4, 0.6])
        self.assertTrue(drift.possible_drift)
        self.assertFalse(drift.reliable)
        self.assertGreater(drift.drift_seconds_per_second, 0)
        outlier = run([0, 0, 1, 0])
        self.assertTrue(outlier.reliable)
        self.assertFalse(outlier.possible_drift)
        self.assertEqual(outlier.estimated_offset, 0)

    def test_missing_features_and_static(self):
        t = np.arange(0, 20, 0.1)
        result = estimate_features(t, {"difference": np.ones(len(t))}, t,
                                   {"difference": np.ones(len(t))}, sampling_rate=10, analysis_duration=20)
        self.assertFalse(result.reliable)
        self.assertIsNone(result.estimated_offset)
        self.assertEqual(result.windows[0]["features"]["flow"]["reason"], "Feature unavailable")


if __name__ == "__main__":
    unittest.main()
