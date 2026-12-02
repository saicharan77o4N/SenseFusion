import csv
import json
import tempfile
import unittest
from pathlib import Path

from src.acquisition.simulate_gps import generate


class SimulatedGpsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.ref = self.root / "reference.csv"
        self.ref.write_text("#sec,nsec,x,y,z\n100,0,0,0,0\n101,0,10,20,30\n102,0,20,40,60\n")
        self.manifest = self.root / "manifest.json"
        self.manifest.write_text(json.dumps({"first_timestamp_ns": 100000000000, "last_timestamp_ns": 102000000000}))
        self.output = self.root / "gps.csv"

    def rows(self):
        with self.output.open(newline="") as f:
            return list(csv.DictReader(f))

    def test_interpolation_and_nanosecond_grid(self):
        self.assertEqual(generate(self.ref, self.manifest, self.output, sampling_hz=2, horizontal_std=0, vertical_std=0), 5)
        rows = self.rows()
        self.assertEqual(int(rows[1]["timestamp_ns"]), 100500000000)
        self.assertEqual([float(rows[1][k]) for k in ("x_m", "y_m", "z_m")], [5, 10, 15])
        self.assertIn("simulated", rows[0]["provenance"])

    def test_seed_reproducible_and_noise(self):
        generate(self.ref, self.manifest, self.output)
        first = self.output.read_bytes()
        generate(self.ref, self.manifest, self.output)
        self.assertEqual(first, self.output.read_bytes())
        generate(self.ref, self.manifest, self.output, seed=43)
        self.assertNotEqual(first, self.output.read_bytes())
        with self.assertRaises(ValueError):
            generate(self.ref, self.manifest, self.output, sampling_hz=0)

    def test_no_extrapolation(self):
        self.manifest.write_text(json.dumps({"first_timestamp_ns": 99000000000, "last_timestamp_ns": 103000000000}))
        generate(self.ref, self.manifest, self.output, sampling_hz=1)
        self.assertEqual([int(r["timestamp_ns"]) for r in self.rows()], [100000000000, 101000000000, 102000000000])
