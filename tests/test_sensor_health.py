import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from src.sensor_health import HealthAspect, HealthDomain, HealthState, SensorHealthMonitor


def find(items, domain, aspect):
    return next(item for item in items if item.domain is domain and item.aspect is aspect)


class SensorHealthTests(unittest.TestCase):
    def setUp(self):
        self.monitor = SensorHealthMonitor.from_mapping({'max_history': 5, 'frozen_repeats': 2, 'stale_after_seconds': 1})

    def test_rgb_healthy_degraded_invalid_and_frozen(self):
        image = np.repeat(np.tile(np.arange(32, dtype=np.uint8), (32, 1))[:, :, None], 3, axis=2)
        frame = SimpleNamespace(sensor_id='cam', timestamp_seconds=1, frame=image, frame_index=1)
        healthy = self.monitor.assess_frame(frame, 'rgb', 1, age_seconds=0)
        self.assertEqual(find(healthy, HealthDomain.DATA_QUALITY, HealthAspect.VALIDITY).state, HealthState.HEALTHY)
        dark = SimpleNamespace(sensor_id='cam', timestamp_seconds=2, frame=np.zeros((32, 32, 3), dtype=np.uint8), frame_index=2)
        degraded = self.monitor.assess_frame(dark, 'rgb', 2, age_seconds=0)
        self.assertEqual(find(degraded, HealthDomain.DATA_QUALITY, HealthAspect.SIGNAL_QUALITY).state, HealthState.DEGRADED)
        bad = SimpleNamespace(sensor_id='cam', timestamp_seconds=3, frame=np.array([[np.nan]], dtype=np.float32))
        invalid = self.monitor.assess_frame(bad, 'rgb', 3, age_seconds=0)
        self.assertEqual(find(invalid, HealthDomain.DATA_QUALITY, HealthAspect.VALIDITY).state, HealthState.INVALID)
        frame.timestamp_seconds = 4
        frame.frame_index = 4
        self.monitor.assess_frame(frame, 'rgb', 4, age_seconds=0)
        frame.timestamp_seconds = 5
        frame.frame_index = 5
        frozen = self.monitor.assess_frame(frame, 'rgb', 5, age_seconds=0)
        self.assertEqual(find(frozen, HealthDomain.DATA_QUALITY, HealthAspect.TEMPORAL_STABILITY).state, HealthState.DEGRADED)
        self.assertEqual(find(frozen, HealthDomain.PHYSICAL_SENSOR, HealthAspect.AVAILABILITY).state, HealthState.HEALTHY)

    def test_thermal_missing_and_stale(self):
        missing = self.monitor.assess_frame(None, 'thermal', 3, age_seconds=None)
        self.assertEqual(find(missing, HealthDomain.PHYSICAL_SENSOR, HealthAspect.AVAILABILITY).state, HealthState.UNAVAILABLE)
        frame = SimpleNamespace(sensor_id='thermal', timestamp_seconds=0, frame=np.zeros((4, 4, 3), dtype=np.uint8), frame_index=0)
        stale = self.monitor.assess_frame(frame, 'thermal', 3, age_seconds=3)
        self.assertEqual(find(stale, HealthDomain.PHYSICAL_SENSOR, HealthAspect.FRESHNESS).state, HealthState.STALE)

    def test_audio_quiet_missing_invalid_and_clipping(self):
        quiet = SimpleNamespace(sensor_id='mic', samples=np.zeros(160, dtype=np.float32), provenance={}, sample_rate=16000, window_id='q', start_timestamp=0.99, end_timestamp=1.0, timeline_offset=0, mission_end_timestamp=1.0)
        items = self.monitor.assess_audio(quiet, 1, age_seconds=0)
        self.assertEqual(find(items, HealthDomain.DATA_QUALITY, HealthAspect.SIGNAL_QUALITY).state, HealthState.HEALTHY)
        self.assertIn('quiet_audio_not_a_failure', find(items, HealthDomain.DATA_QUALITY, HealthAspect.SIGNAL_QUALITY).reasons)
        clipped = SimpleNamespace(sensor_id='mic', samples=np.ones(160, dtype=np.float32), provenance={}, sample_rate=16000, window_id='c', start_timestamp=1.99, end_timestamp=2.0, timeline_offset=0, mission_end_timestamp=2.0)
        self.assertEqual(find(self.monitor.assess_audio(clipped, 2, age_seconds=0), HealthDomain.DATA_QUALITY, HealthAspect.SIGNAL_QUALITY).state, HealthState.DEGRADED)
        bad = SimpleNamespace(sensor_id='mic', samples=np.array([np.nan], dtype=np.float32), provenance={})
        self.assertEqual(find(self.monitor.assess_audio(bad, 3, age_seconds=0), HealthDomain.DATA_QUALITY, HealthAspect.VALIDITY).state, HealthState.INVALID)
        self.assertEqual(find(self.monitor.assess_audio(None, 4), HealthDomain.PHYSICAL_SENSOR, HealthAspect.AVAILABILITY).state, HealthState.UNAVAILABLE)

    def test_numeric_validity_and_detector_statuses(self):
        gas = SimpleNamespace(sensor_id='gas-a', timestamp_seconds=1, measurements={'co_ppm': 1, 'h2s_ppm': 2, 'oxygen_percent': 20}, provenance={'source': 'synthetic'})
        self.assertEqual(find(self.monitor.assess_numeric(gas, 'gas', 1, age_seconds=0), HealthDomain.DATA_QUALITY, HealthAspect.VALIDITY).state, HealthState.HEALTHY)
        gas.measurements['oxygen_percent'] = 101
        self.assertEqual(find(self.monitor.assess_numeric(gas, 'gas', 2, age_seconds=1), HealthDomain.DATA_QUALITY, HealthAspect.VALIDITY).state, HealthState.INVALID)
        self.assertEqual(self.monitor.assess_detector('yamnet', SimpleNamespace(status='skipped'), 2).state, HealthState.UNKNOWN)
        self.assertEqual(self.monitor.assess_detector('ast', SimpleNamespace(status='error'), 2).state, HealthState.FAILED)
        self.assertEqual(self.monitor.assess_detector('speech', SimpleNamespace(status='success'), 2).provenance['consumer_of'], 'audio')

    def test_repeated_audio_window_does_not_advance_history(self):
        window = SimpleNamespace(sensor_id='mic', window_id='one', sample_rate=16000,
            mission_end_timestamp=1.0, start_timestamp=.99, end_timestamp=1., timeline_offset=0, samples=np.zeros(160, dtype=np.float32), provenance={})
        for _ in range(5):
            result = self.monitor.assess_audio(window, 1, age_seconds=0)
        self.assertEqual(find(result, HealthDomain.DATA_QUALITY, HealthAspect.TEMPORAL_STABILITY).state, HealthState.HEALTHY)
        window.window_id = 'two'
        window.start_timestamp, window.end_timestamp, window.mission_end_timestamp = 1.99, 2., 2.
        result = self.monitor.assess_audio(window, 2, age_seconds=0)
        self.assertEqual(find(result, HealthDomain.DATA_QUALITY, HealthAspect.TEMPORAL_STABILITY).state, HealthState.DEGRADED)

    def test_negative_age_and_independent_gas_values(self):
        gas = SimpleNamespace(sensor_id='gas', timestamp_seconds=2, measurements={'co_ppm': float('nan'), 'h2s_ppm': 2, 'oxygen_percent': 20}, provenance={})
        items = self.monitor.assess_numeric(gas, 'gas', 1, age_seconds=-1)
        self.assertEqual(find(items, HealthDomain.PHYSICAL_SENSOR, HealthAspect.FRESHNESS).state, HealthState.INVALID)
        metrics = find(items, HealthDomain.DATA_QUALITY, HealthAspect.VALIDITY).metrics
        self.assertEqual((metrics['co_ppm_valid'], metrics['h2s_ppm_valid'], metrics['oxygen_percent_valid']), (0, 1, 1))

    def test_missing_keeps_identity_and_recovers(self):
        gas = SimpleNamespace(sensor_id='gas-a', timestamp_seconds=1, measurements={'co_ppm': 1, 'h2s_ppm': 2, 'oxygen_percent': 20}, provenance={})
        self.monitor.assess_numeric(gas, 'gas', 1, age_seconds=0)
        missing = self.monitor.assess_numeric(None, 'gas', 2)
        self.assertEqual(find(missing, HealthDomain.PHYSICAL_SENSOR, HealthAspect.AVAILABILITY).sensor_id, 'gas-a')
        recovered = self.monitor.assess_numeric(gas, 'gas', 2, age_seconds=1)
        self.assertEqual(find(recovered, HealthDomain.PHYSICAL_SENSOR, HealthAspect.AVAILABILITY).state, HealthState.RECOVERING)
        repeated = self.monitor.assess_numeric(gas, 'gas', 2.1, age_seconds=1.1)
        self.assertEqual(find(repeated, HealthDomain.PHYSICAL_SENSOR, HealthAspect.AVAILABILITY).state, HealthState.RECOVERING)
        gas.timestamp_seconds = 3
        new = self.monitor.assess_numeric(gas, 'gas', 3, age_seconds=0)
        self.assertEqual(find(new, HealthDomain.PHYSICAL_SENSOR, HealthAspect.AVAILABILITY).state, HealthState.HEALTHY)

    def test_causal_timing_rejects_future_inconsistent_and_backwards(self):
        def reading(t): return SimpleNamespace(sensor_id='gas', timestamp_seconds=t, measurements={'co_ppm': 1, 'h2s_ppm': 2, 'oxygen_percent': 20}, provenance={})
        for stamp, now, age in ((2, 1, -1), (1, 2, 0), (float('nan'), 2, 0)):
            result = self.monitor.assess_numeric(reading(stamp), 'gas', now, age_seconds=age)
            self.assertEqual(find(result, HealthDomain.PHYSICAL_SENSOR, HealthAspect.FRESHNESS).state, HealthState.INVALID)
        self.monitor.assess_numeric(reading(3), 'gas', 3, age_seconds=0)
        result = self.monitor.assess_numeric(reading(2), 'gas', 4, age_seconds=2)
        self.assertEqual(find(result, HealthDomain.PHYSICAL_SENSOR, HealthAspect.FRESHNESS).state, HealthState.INVALID)

    def test_thermal_offset_freshness_boundary_and_isolation(self):
        frame = SimpleNamespace(sensor_id='thermal', timestamp_seconds=3., frame_index=3, frame=np.zeros((8,8,3), dtype=np.uint8))
        gas = SimpleNamespace(sensor_id='gas', timestamp_seconds=1., measurements={'co_ppm': 1, 'h2s_ppm': 2, 'oxygen_percent': 20}, provenance={})
        env = SimpleNamespace(video=SimpleNamespace(frames={'thermal':frame}), gas=gas, temperature=None, gas_state='current')
        mission = SimpleNamespace(environment=env, audio=None)
        with patch.object(self.monitor, 'assess_audio', side_effect=ValueError('broken audio')):
            report = self.monitor.assess_mission(mission, 4., thermal_offset=1., max_ages={'gas': 3.})
        thermal = [x for x in report.observations if x.modality == 'thermal']
        fresh = find(thermal, HealthDomain.PHYSICAL_SENSOR, HealthAspect.FRESHNESS)
        self.assertEqual(fresh.measurement_timestamp_seconds, 4.)
        self.assertEqual(fresh.state, HealthState.HEALTHY)
        gas_items = [x for x in report.observations if x.modality == 'gas']
        self.assertEqual(find(gas_items, HealthDomain.PHYSICAL_SENSOR, HealthAspect.FRESHNESS).state, HealthState.HEALTHY)
        self.assertTrue(any('assessment_error' in r for x in report.observations for r in x.reasons))
        report = self.monitor.assess_mission(mission, 4.01, thermal_offset=1., max_ages={'gas': 3.})
        gas_items = [x for x in report.observations if x.modality == 'gas']
        self.assertEqual(find(gas_items, HealthDomain.PHYSICAL_SENSOR, HealthAspect.FRESHNESS).state, HealthState.STALE)

    def test_frame_cache_reuses_statistics_but_updates_freshness(self):
        frame = SimpleNamespace(sensor_id='cam', timestamp_seconds=1., frame_index=0, frame=np.zeros((10,10,3), dtype=np.uint8))
        with patch.object(self.monitor, '_frame_statistics', wraps=self.monitor._frame_statistics) as stats:
            self.monitor.assess_frame(frame, 'rgb', 1., age_seconds=0.)
            items = self.monitor.assess_frame(frame, 'rgb', 3., age_seconds=2.)
            self.assertEqual(stats.call_count, 1)
            self.assertEqual(find(items, HealthDomain.PHYSICAL_SENSOR, HealthAspect.FRESHNESS).state, HealthState.STALE)
            frame.timestamp_seconds, frame.frame_index = 4., 1
            self.monitor.assess_frame(frame, 'rgb', 4., age_seconds=0.)
            self.assertEqual(stats.call_count, 2)

    def test_upstream_stale_overrides_longer_limit(self):
        gas = SimpleNamespace(sensor_id='gas', timestamp_seconds=1., measurements={'co_ppm': 1, 'h2s_ppm': 2, 'oxygen_percent': 20}, provenance={})
        env = SimpleNamespace(video=SimpleNamespace(frames={}), gas=gas, temperature=None, gas_state='stale')
        report = self.monitor.assess_mission(SimpleNamespace(environment=env, audio=None), 2., max_ages={'gas': 10.})
        items = [x for x in report.observations if x.modality == 'gas']
        self.assertEqual(find(items, HealthDomain.PHYSICAL_SENSOR, HealthAspect.FRESHNESS).state, HealthState.STALE)

    def test_inconsistent_acquisition_age_is_rejected(self):
        gas = SimpleNamespace(sensor_id='gas', timestamp_seconds=1., measurements={'co_ppm': 1, 'h2s_ppm': 2, 'oxygen_percent': 20}, provenance={})
        env = SimpleNamespace(video=SimpleNamespace(timestamp_seconds=2., frames={}), gas=gas, gas_age_seconds=0., temperature=None)
        report = self.monitor.assess_mission(SimpleNamespace(environment=env, audio=None), 2.5)
        items = [x for x in report.observations if x.modality == 'gas']
        result = find(items, HealthDomain.PHYSICAL_SENSOR, HealthAspect.FRESHNESS)
        self.assertEqual(result.state, HealthState.INVALID)
        self.assertEqual(result.measurement_age_seconds, 1.5)
        self.assertIn('acquisition_age_inconsistent', result.reasons)

    def test_audio_rejects_duration_and_nonfinite_values(self):
        window = SimpleNamespace(sensor_id='mic', window_id='one', sample_rate=16000, mission_end_timestamp=1.,
            start_timestamp=0., end_timestamp=1., timeline_offset=0., samples=np.zeros(160, dtype=np.float32), provenance={})
        result = self.monitor.assess_audio(window, 1., age_seconds=0.)
        self.assertEqual(find(result, HealthDomain.DATA_QUALITY, HealthAspect.VALIDITY).state, HealthState.INVALID)
        window.window_id, window.start_timestamp, window.end_timestamp, window.mission_end_timestamp = 'two', 1.99, 2., 2.
        window.samples[0] = np.nan
        result = self.monitor.assess_audio(window, 2., age_seconds=0.)
        self.assertEqual(find(result, HealthDomain.DATA_QUALITY, HealthAspect.VALIDITY).state, HealthState.INVALID)


if __name__ == '__main__':
    unittest.main()
