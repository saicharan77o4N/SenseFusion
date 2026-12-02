import math
import unittest

from src.acquisition.environment_pipeline import EnvironmentalObservation
from src.acquisition.numeric_sensor import SensorReading
from src.acquisition.replay_engine import MultimodalObservation
from src.perception.environment_detector import EnvironmentDetector


class EnvironmentDetectorTests(unittest.TestCase):
    def setUp(self):
        self.detector = EnvironmentDetector()

    def observation(self, now, co=1, h2s=0, oxygen=21, temp=20, *, gas_state='current', temp_state='current', gas_stamp=None, temp_stamp=None):
        gas_stamp = now if gas_stamp is None else gas_stamp
        temp_stamp = now if temp_stamp is None else temp_stamp
        gas = SensorReading('gas', gas_stamp, {'co_ppm':co, 'h2s_ppm':h2s, 'oxygen_percent':oxygen}, {'data_source':'simulated'}) if gas_state != 'unavailable' else None
        temperature = SensorReading('temperature', temp_stamp, {'temperature_c':temp}, {'data_source':'simulated'}) if temp_state != 'unavailable' else None
        return EnvironmentalObservation(MultimodalObservation(now, {}), gas, temperature,
            now-gas_stamp if gas else None, now-temp_stamp if temperature else None, gas_state, temp_state)

    def test_boundaries_and_separate_rules(self):
        result = self.detector.process(self.observation(0, co=25, h2s=10, oxygen=19, temp=60))
        self.assertEqual(result.metrics['co_ppm'].severity, 'warning')
        self.assertEqual(result.metrics['h2s_ppm'].severity, 'critical')
        self.assertEqual(result.metrics['oxygen_percent'].severity, 'critical')
        self.assertEqual(result.metrics['temperature_c'].severity, 'critical')
        rule = result.metrics['co_ppm'].triggered_rules[0]
        self.assertEqual((rule.rule_id, rule.operator, rule.threshold), ('demo_co_warning', '>=', 25))
        self.assertEqual(result.metrics['co_ppm'].provenance['data_source'], 'simulated')

    def test_missing_stale_and_invalid_independently(self):
        result = self.detector.process(self.observation(2, co=math.nan, oxygen=101, temp=85))
        self.assertEqual(result.metrics['co_ppm'].state, 'invalid')
        self.assertEqual(result.metrics['oxygen_percent'].state, 'invalid')
        self.assertEqual(result.metrics['h2s_ppm'].state, 'current')
        self.assertEqual(result.metrics['temperature_c'].severity, 'critical')
        result = self.detector.process(self.observation(3, co=500, gas_state='stale', gas_stamp=0, temp_state='unavailable'))
        self.assertEqual(result.metrics['co_ppm'].severity, 'unknown')
        self.assertEqual(result.metrics['co_ppm'].measurement, 500)
        self.assertEqual(result.metrics['temperature_c'].state, 'unavailable')
        self.assertEqual(result.metrics['temperature_c'].severity, 'unknown')

    def test_unique_reading_trend_and_duplicates(self):
        first = self.observation(0, co=1)
        self.detector.process(first)
        for now in (0.1, 0.2, 0.3):
            out = self.detector.process(self.observation(now, co=1, gas_stamp=0))
        self.assertEqual(out.metrics['co_ppm'].trend, 'insufficient_history')
        self.detector.process(self.observation(1, co=2))
        out = self.detector.process(self.observation(2, co=3))
        self.assertEqual(out.metrics['co_ppm'].trend, 'rising')
        bad = self.detector.process(self.observation(2.1, co=4, gas_stamp=2))
        self.assertEqual(bad.metrics['co_ppm'].state, 'invalid')
        self.assertEqual(len(self.detector.history['co_ppm']), 3)

    def test_falling_stable_and_replay_rewind(self):
        for t, co in enumerate((5, 4, 3)):
            out = self.detector.process(self.observation(t, co=co))
        self.assertEqual(out.metrics['co_ppm'].trend, 'falling')
        for t in (20, 21, 22):
            out = self.detector.process(self.observation(t, co=2))
        self.assertEqual(out.metrics['co_ppm'].trend, 'stable')
        with self.assertRaises(ValueError):
            self.detector.process(self.observation(1))

    def test_future_or_inconsistent_age_is_invalid(self):
        result = self.detector.process(self.observation(0, gas_stamp=1))
        self.assertEqual(result.metrics['co_ppm'].state, 'invalid')
        self.assertEqual(result.metrics['temperature_c'].state, 'current')

    def test_held_sample_expires_from_trend_without_being_readded(self):
        for t, co in enumerate((1, 2, 3)):
            self.detector.process(self.observation(t, co=co))
        out = self.detector.process(self.observation(20, co=3, gas_stamp=2))
        self.assertEqual(out.metrics['co_ppm'].trend, 'insufficient_history')
        self.assertEqual(len(self.detector.history['co_ppm']), 0)
        self.detector.process(self.observation(21, co=3, gas_stamp=2))
        self.assertEqual(len(self.detector.history['co_ppm']), 0)


if __name__ == '__main__':
    unittest.main()
