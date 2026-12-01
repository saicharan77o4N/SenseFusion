"""Tests for simulated environmental datasets."""

import csv
import tempfile
import unittest
from pathlib import Path

from src.acquisition.simulate_environment import (GAS_COLUMNS, TEMPERATURE_COLUMNS,
                                                   RANGES, simulate_environment, write_csv)


class EnvironmentSimulationTests(unittest.TestCase):
    def test_reproducibility_and_provenance(self):
        first = simulate_environment(seed=42)
        self.assertEqual(first, simulate_environment(seed=42))
        self.assertNotEqual(first, simulate_environment(seed=43))
        self.assertEqual(len(first[0]), 186)
        self.assertEqual(len(first[1]), 186)
        self.assertTrue(all(row["data_source"] == "simulated" and row["random_seed"] == 42
                            for rows in first for row in rows))

    def test_timestamps_duration_and_columns(self):
        gas, temperature = simulate_environment(duration=2.2, sampling_rate=2)
        self.assertEqual([row["timestamp_seconds"] for row in gas], [0, 0.5, 1, 1.5, 2])
        self.assertEqual([row["timestamp_seconds"] for row in gas],
                         [row["timestamp_seconds"] for row in temperature])
        self.assertEqual(set(gas[0]), set(GAS_COLUMNS))
        self.assertEqual(set(temperature[0]), set(TEMPERATURE_COLUMNS))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "gas.csv"
            write_csv(path, gas, GAS_COLUMNS)
            with path.open(newline="", encoding="utf-8") as source:
                reader = csv.DictReader(source)
                self.assertEqual(reader.fieldnames, list(GAS_COLUMNS))
                self.assertEqual(len(list(reader)), 5)

    def test_ranges_and_mission_progression(self):
        gas, temperature = simulate_environment()
        for row in gas + temperature:
            for name, (low, high) in RANGES.items():
                if name in row:
                    self.assertLessEqual(low, row[name])
                    self.assertLessEqual(row[name], high)
        self.assertGreater(gas[111]["co_ppm"], gas[0]["co_ppm"])
        self.assertGreater(gas[111]["co_ppm"], gas[-1]["co_ppm"])
        self.assertLess(gas[111]["oxygen_percent"], gas[0]["oxygen_percent"])
        self.assertGreater(temperature[111]["temperature_c"], temperature[-1]["temperature_c"])

    def test_invalid_settings(self):
        for kwargs in ({"duration": 0}, {"sampling_rate": 0}, {"seed": -1}, {"points": (0, 0.5, 0.4, 1)}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                simulate_environment(**kwargs)


if __name__ == "__main__":
    unittest.main()
