import tempfile
import unittest
from pathlib import Path

from src.acquisition.imu_sensor import ImuSensor


class ImuTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "imu.csv"
        self.header = "#counter,sec,nsec,wx [rad s^-1],wy [rad s^-1],wz [rad s^-1],ax [m s^-2],ay [m s^-2],az [m s^-2]\n"
        self.path.write_text(self.header + "0,1583836591,1,1,2,3,4,5,6\n1,1583836591,2,7,8,9,10,11,12\n2,1583836591,3,1,2,3,4,5,6\n")
        self.origin = 1583836591000000000

    def test_exact_boundaries_no_duplicates(self):
        with ImuSensor(self.path, self.origin) as sensor:
            first = sensor.read_interval(self.origin, self.origin + 2)
            self.assertEqual([v.timestamp_ns for v in first], [self.origin + 1, self.origin + 2])
            self.assertEqual(first[0].relative_timestamp_ns, 1)
            self.assertEqual(first[0].acceleration_m_s2, (4, 5, 6))
            self.assertEqual([v.timestamp_ns for v in sensor.read_interval(self.origin + 2, self.origin + 3)], [self.origin + 3])
            self.assertEqual(sensor.read_interval(self.origin + 3, self.origin + 5), [])
            with self.assertRaises(ValueError):
                sensor.read_interval(self.origin, self.origin + 5)

    def test_malformed_and_empty(self):
        for contents in (self.header, "bad,header\n1,2\n", self.header + "0,1,0,nan,0,0,0,0,0\n"):
            self.path.write_text(contents)
            with self.assertRaises(ValueError):
                ImuSensor(self.path, 0)

    def test_invalid_later_row_closes(self):
        self.path.write_text(self.header + "0,1,1,1,2,3,4,5,6\n1,1,1,1,2,3,4,5,6\n")
        sensor = ImuSensor(self.path, 0)
        with self.assertRaises(ValueError):
            sensor.read_interval(0, 1000000001)
        self.assertTrue(sensor._file.closed)


if __name__ == "__main__":
    unittest.main()
