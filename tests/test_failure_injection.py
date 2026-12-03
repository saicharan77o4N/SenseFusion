import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np

from src.acquisition.audio_sensor import AudioSelection, AudioWindow
from src.acquisition.environment_pipeline import EnvironmentalObservation
from src.acquisition.failure_injection import FailureInjector, FailureInterval, FailureMode
from src.acquisition.mission_pipeline import MissionObservation
from src.acquisition.numeric_sensor import SensorReading
from src.acquisition.replay_engine import MultimodalObservation
from src.acquisition.video_sensor import SensorFrame
from src.sensor_health import HealthAspect, HealthDomain, HealthState, SensorHealthMonitor


def aspect(items, kind):
    return next(x for x in items if x.domain is HealthDomain.DATA_QUALITY and x.aspect is kind)


def mission(t, value=100):
    image = np.full((32, 32, 3), value, dtype=np.uint8)
    frames = {m: SensorFrame(m, int(t * 10), t, image.copy()) for m in ('rgb', 'thermal')}
    video = MultimodalObservation(t, frames)
    gas = SensorReading('gas', t, {'co_ppm': 1., 'h2s_ppm': 2., 'oxygen_percent': 20.}, {'source': 'test'})
    temp = SensorReading('temperature', t, {'temperature_c': 22.}, {'source': 'test'})
    env = EnvironmentalObservation(video, gas, temp, 0., 0., 'current', 'current')
    audio = AudioWindow('mic', str(t), t - 1, t, 16000, np.full(16000, .1, dtype=np.float32), {}, 0.)
    return MissionObservation(env, audio, 0., 'new', True)


class FailureInjectionTests(unittest.TestCase):
    def test_boundaries_restoration_precedence_and_originals(self):
        engine = FailureInjector([FailureInterval('rgb', FailureMode.BLACKOUT, 2, 4),
                                  FailureInterval('rgb', FailureMode.UNAVAILABLE, 3, 3.5)])
        clean = mission(1)
        out, state = engine.apply_mission(clean, 1)
        self.assertEqual(out.environment.video.frames['rgb'].frame[0, 0, 0], 100)
        original = mission(2)
        out, state = engine.apply_mission(original, 2)
        self.assertEqual(out.environment.video.frames['rgb'].frame[0, 0, 0], 0)
        self.assertEqual(original.environment.video.frames['rgb'].frame[0, 0, 0], 100)
        out, _ = engine.apply_mission(mission(3), 3)
        self.assertIsNone(out.environment.video.frames['rgb'])
        out, state = engine.apply_mission(mission(4), 4)
        self.assertEqual(out.environment.video.frames['rgb'].frame[0, 0, 0], 100)
        self.assertEqual(state.restorations[0].modality, 'rgb')

    def test_frozen_advances_timestamp_stale_does_not(self):
        engine = FailureInjector([FailureInterval('rgb', FailureMode.FROZEN, 2, 4), FailureInterval('gas', FailureMode.STALE, 2, 4)])
        engine.apply_mission(mission(1), 1)
        a, _ = engine.apply_mission(mission(2, 30), 2)
        b, _ = engine.apply_mission(mission(3, 80), 3)
        self.assertTrue(np.array_equal(a.environment.video.frames['rgb'].frame, b.environment.video.frames['rgb'].frame))
        self.assertEqual(b.environment.video.frames['rgb'].timestamp_seconds, 3)
        self.assertEqual(b.environment.gas.timestamp_seconds, 1)
        self.assertEqual(b.environment.gas_state, 'stale')
        c, _ = engine.apply_mission(mission(4, 90), 4)
        self.assertEqual(c.environment.gas.timestamp_seconds, 4)
        self.assertEqual(c.environment.gas_state, 'current')

    def test_audio_context_failure_and_deterministic_noise(self):
        intervals = [FailureInterval('audio', FailureMode.NOISE, 2, 3)]
        long = AudioWindow('mic', 'long', 1, 4, 16000, np.full(48000, .1, dtype=np.float32), {}, 0.)
        short = AudioWindow('mic', 'short', 2, 3, 16000, np.full(16000, .1, dtype=np.float32), {}, 0.)
        a, b = FailureInjector(intervals, seed=1), FailureInjector(intervals, seed=1)
        a.advance(4); b.advance(4)
        # Use context windows with end after the most recent boundary.
        long = replace(long, end_timestamp=4.5, samples=np.full(56000, .1, dtype=np.float32))
        short = replace(short, start_timestamp=1.5, end_timestamp=3.5, samples=np.full(32000, .1, dtype=np.float32))
        x = a.apply_audio(AudioSelection(long, .5, 'new', True), 5)
        y = b.apply_audio(AudioSelection(short, 1.5, 'new', True), 5)
        np.testing.assert_array_equal(x.window.samples[16000:32000], y.window.samples[8000:24000])
        self.assertTrue(np.all(long.samples == np.float32(.1)))
        absent = FailureInjector([FailureInterval('audio', FailureMode.UNAVAILABLE, 2, 3)])
        absent.advance(4)
        self.assertIsNone(absent.apply_audio(AudioSelection(long, .5, 'new', True), 5).window)

    def test_manual_disable_enable_and_nonretroactive(self):
        engine = FailureInjector()
        engine.apply_mission(mission(1), 1)
        engine.disable('audio', 2)
        out, state = engine.apply_mission(mission(2), 2)
        self.assertIsNone(out.audio)
        engine.enable('audio', 3)
        out, state = engine.apply_mission(mission(3), 3)
        self.assertTrue(any(e.modality == 'audio' for e in state.restorations))
        self.assertIsNone(out.audio)  # old context overlaps the unavailable interval
        with self.assertRaises(ValueError): engine.disable('audio', 2)

    def test_visual_audio_and_numeric_modes_preserve_sources(self):
        modes = [('rgb', FailureMode.BLUR), ('thermal', FailureMode.LOW_CONTRAST),
                 ('audio', FailureMode.CLIPPING), ('gas', FailureMode.INVALID),
                 ('temperature', FailureMode.UNAVAILABLE)]
        for modality, mode in modes:
            with self.subTest(modality=modality, mode=mode):
                original = mission(2)
                engine = FailureInjector([FailureInterval(modality, mode, 1, 3)])
                out, _ = engine.apply_mission(original, 2)
                if mode is FailureMode.LOW_CONTRAST:
                    self.assertEqual(out.environment.video.frames['thermal'].frame.std(), 0)
                elif mode is FailureMode.CLIPPING:
                    self.assertTrue(np.all(np.abs(out.audio.samples) == 1))
                    self.assertTrue(np.all(original.audio.samples == np.float32(.1)))
                elif mode is FailureMode.INVALID:
                    self.assertEqual(out.environment.gas_state, 'current')
                    self.assertTrue(np.isnan(out.environment.gas.measurements['co_ppm']))
                    self.assertEqual(original.environment.gas.measurements['co_ppm'], 1)
                elif mode is FailureMode.UNAVAILABLE:
                    self.assertIsNone(out.environment.temperature)
                else:
                    self.assertIsNot(out.environment.video.frames['rgb'].frame, original.environment.video.frames['rgb'].frame)

    def test_sparse_replay_records_audio_restoration(self):
        engine = FailureInjector([FailureInterval('audio', FailureMode.UNAVAILABLE, 2, 3)])
        engine.advance(1)
        state = engine.advance(4)
        self.assertEqual(state.restorations[0].timestamp_seconds, 3)
        self.assertGreater(state.audio_generation, 0)
        old = mission(2).audio
        self.assertIsNone(engine.apply_audio(AudioSelection(old, 2., 'previous', False), 4).window)

    def test_visual_revision_invalidates_cache_without_advancing_history(self):
        source = mission(2)
        pattern = np.indices((32, 32)).sum(axis=0) % 2 * 200 + 20
        original = replace(source.environment.video.frames['rgb'], frame=np.repeat(pattern[:, :, None], 3, axis=2).astype(np.uint8))
        source.environment.video.frames['rgb'] = original
        monitor = SensorHealthMonitor()
        first = monitor.assess_frame(original, 'rgb', 2., age_seconds=0.)
        engine = FailureInjector([FailureInterval('rgb', FailureMode.BLACKOUT, 2, 3)])
        injected, _ = engine.apply_mission(source, 2)
        changed = injected.environment.video.frames['rgb']
        self.assertEqual((changed.sensor_id, changed.timestamp_seconds, changed.frame_index), (original.sensor_id, original.timestamp_seconds, original.frame_index))
        result = monitor.assess_frame(changed, 'rgb', 2., age_seconds=0.)
        self.assertEqual(aspect(result, HealthAspect.SIGNAL_QUALITY).metrics['brightness'], 0.)
        self.assertGreater(aspect(first, HealthAspect.SIGNAL_QUALITY).metrics['brightness'], 0.)
        self.assertEqual(aspect(result, HealthAspect.TEMPORAL_STABILITY).metrics['consecutive_identical_samples'], 1.)
        repeated = monitor.assess_frame(changed, 'rgb', 2., age_seconds=0.)
        self.assertEqual(aspect(repeated, HealthAspect.TEMPORAL_STABILITY).metrics['consecutive_identical_samples'], 1.)
        restored, _ = engine.apply_mission(source, 3)
        result = monitor.assess_frame(restored.environment.video.frames['rgb'], 'rgb', 3., age_seconds=1.)
        self.assertGreater(aspect(result, HealthAspect.SIGNAL_QUALITY).metrics['brightness'], 0.)
        self.assertEqual(aspect(result, HealthAspect.TEMPORAL_STABILITY).metrics['consecutive_identical_samples'], 1.)

    def test_audio_revision_keeps_identity_and_revalidates_same_window(self):
        source = mission(2).audio
        monitor = SensorHealthMonitor()
        monitor.assess_audio(source, 2., age_seconds=0.)
        engine = FailureInjector([FailureInterval('audio', FailureMode.CLIPPING, 1, 3)])
        engine.advance(2)
        changed = engine.apply_audio(AudioSelection(source, 0., 'new', True), 2).window
        self.assertEqual(changed.window_id, source.window_id)
        self.assertEqual(changed.end_timestamp, source.end_timestamp)
        result = monitor.assess_audio(changed, 2., age_seconds=0.)
        self.assertEqual(aspect(result, HealthAspect.VALIDITY).state, HealthState.HEALTHY)
        self.assertEqual(aspect(result, HealthAspect.SIGNAL_QUALITY).state, HealthState.DEGRADED)
        repeated = monitor.assess_audio(changed, 2., age_seconds=0.)
        self.assertEqual(aspect(repeated, HealthAspect.TEMPORAL_STABILITY).metrics['consecutive_identical_samples'], 1.)
        restored = monitor.assess_audio(source, 2., age_seconds=0.)
        self.assertNotEqual(aspect(restored, HealthAspect.SIGNAL_QUALITY).state, HealthState.DEGRADED)

    def test_same_time_manual_pulse_invalidates_audio_and_visual(self):
        engine = FailureInjector()
        source = mission(2)
        engine.apply_mission(source, 2)
        for modality in ('audio', 'rgb'):
            engine.disable(modality, 2)
            engine.enable(modality, 2)
        out, state = engine.apply_mission(source, 2)
        self.assertGreater(state.audio_generation, 0)
        self.assertEqual({event.modality for event in state.restorations}, {'audio', 'rgb'})
        self.assertIsNone(out.audio)
        self.assertIsNone(out.environment.video.frames['rgb'])
        out, state = engine.apply_mission(mission(3), 3)
        self.assertIsNotNone(out.audio)
        self.assertIsNotNone(out.environment.video.frames['rgb'])


if __name__ == '__main__': unittest.main()
