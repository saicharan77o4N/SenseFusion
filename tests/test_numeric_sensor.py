import tempfile
import unittest
from pathlib import Path

from src.acquisition.numeric_sensor import NumericSensor


class NumericSensorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "readings.csv"

    def write(self, content):
        self.path.write_text(content, encoding="utf-8")

    def sensor(self, **kwargs):
        return NumericSensor(self.path, "test", ["value"], provenance_columns=["source"], **kwargs)

    def test_causal_age_end_and_backward(self):
        self.write("timestamp_seconds,value,source\n1,10,simulated\n3,30,simulated\n")
        with self.sensor(max_age=1) as sensor:
            self.assertEqual(sensor.read_at(-1).state, "unavailable")
            first = sensor.read_at(1.5)
            self.assertEqual(first.reading.measurements["value"], 10)
            self.assertEqual(first.reading.timestamp_seconds, 1)
            self.assertEqual(first.reading.provenance["source"], "simulated")
            self.assertEqual(first.age_seconds, 0.5)
            self.assertEqual(sensor.read_at(2).state, "current")
            self.assertEqual(sensor.read_at(2.5).state, "stale")
            self.assertEqual(sensor.read_at(3).reading.measurements["value"], 30)
            self.assertEqual(sensor.read_at(10).state, "stale")
            with self.assertRaises(ValueError):
                sensor.read_at(9)

    def test_invalid_header_empty_and_rows(self):
        for content in ("timestamp_seconds,wrong,source\n1,1,x\n", "timestamp_seconds,value,source\n",
                        "timestamp_seconds,value,source\n1,nan,x\n", "timestamp_seconds,value,source\n1,,x\n",
                        "timestamp_seconds,value,source\n1,2,\n", "timestamp_seconds,value,source\n1,2,x,extra\n"):
            with self.subTest(content=content):
                self.write(content)
                with self.assertRaises(ValueError):
                    self.sensor()

    def test_late_bad_timestamp_is_detected_and_closed(self):
        for later in ("1,3,x", "0,3,x", "inf,3,x", "2,broken,x"):
            self.write("timestamp_seconds,value,source\n1,2,x\n" + later + "\n")
            sensor = self.sensor()
            with self.assertRaises(ValueError):
                sensor.read_at(1)
            with self.assertRaises(ValueError):
                sensor.read_at(2)

    def test_configurable_columns(self):
        self.write("time,foo,origin\n0,5,test\n")
        with NumericSensor(self.path, "other", ["foo"], timestamp_column="time", provenance_columns=["origin"]) as sensor:
            self.assertEqual(sensor.read_at(0).reading.measurements, {"foo": 5})


if __name__ == "__main__":
    unittest.main()
