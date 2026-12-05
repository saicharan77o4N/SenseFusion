import json
import unittest
from dataclasses import replace

from src.rescue.mission_navigation import MissionNavigation
from src.runtime import (
    MissionDefinition, MissionMode, MissionRuntime, MissionSample, PlaybackController, RuntimeState,
    validate_report_identity,
)
from tests.test_trajectory_cache import decision


class FixtureSource:
    def __init__(self, mission, times=(0, 500_000_000, 1_000_000_000)):
        self.mission = mission
        self.times = iter(times)
        self.current = None
        self.closed = 0
        self.assessed = 0
        self.reads = 0
        self.override_sample = None
        self.override_report = None
        self.advance_error = self.assess_error = self.close_error = None

    def advance(self):
        self.reads += 1
        if self.advance_error:
            raise self.advance_error
        if self.override_sample is not None:
            return self.override_sample
        t = next(self.times, None)
        if t is None:
            return None
        self.current = MissionSample(self.mission, t, {'nested': {'value': 1}})
        return self.current

    def assess(self, sample):
        if self.assess_error:
            raise self.assess_error
        if sample is not self.current:
            raise AssertionError('must retain exact live sample')
        self.assessed += 1
        return self.override_report or MissionSample(self.mission, sample.timestamp_ns,
                     {'preferred_candidate': 'fixture', 'assessment_number': self.assessed})

    def close(self):
        self.closed += 1
        if self.close_error:
            raise self.close_error


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.sources = []
        self.definition = MissionDefinition('fixture', MissionMode.SYNTHETIC)

    def factory(self, mission):
        source = FixtureSource(mission)
        self.sources.append(source)
        return source

    def runtime(self, **kwargs):
        return MissionRuntime(self.definition, self.factory, **kwargs)

    def test_idle_and_start(self):
        r = self.runtime()
        self.assertEqual(r.snapshot()['state'], 'idle')
        self.assertIsNone(r.snapshot()['mission'])
        s = r.start()
        self.assertTrue(s['mission']['synthetic'])
        self.assertEqual(s['time_basis'], 'mission_relative_ns')
        self.assertEqual(s['processed_ticks'], 0)
        self.assertEqual(self.sources[0].reads, 0)

    def test_pause_step_resume(self):
        r = self.runtime(); r.start(); r.poll(); r.pause()
        self.assertEqual(self.sources[0].reads, 1)
        s = r.step()
        self.assertEqual(s['state'], 'paused')
        self.assertEqual(s['processed_ticks'], 2)
        self.assertEqual(s['elapsed_ns'], 500_000_000)
        r.resume(); self.assertEqual(r.poll()['processed_ticks'], 3)

    def test_paused_start(self):
        r = self.runtime(); r.start(paused=True)
        self.assertEqual(r.step()['state'], 'paused')

    def test_cached_tick_json_detaches_snapshots_and_preserves_assessment(self):
        r = self.runtime(cache_tick_json=True)
        r.start()
        snapshot = r.poll()
        snapshot['current']['nested']['value'] = 99
        self.assertEqual(r.snapshot()['current'], {'nested': {'value': 1}})
        self.assertEqual(r.assess()['data']['preferred_candidate'], 'fixture')
        self.assertIsNone(r.stop()['current'])

    def test_recorded_compact_publication_keeps_full_evidence_and_assessment(self):
        self.definition = MissionDefinition('fixture', MissionMode.RECORDED_PERCEPTION)
        r = self.runtime(cache_tick_json=True)
        playback = PlaybackController(r, speed=None, bounded_catchup=True)
        playback.start()
        compact = playback.poll(compact=True)['runtime']
        self.assertEqual(compact['current'], {})
        self.assertEqual(compact['processed_ticks'], 1)
        full = playback.status()['runtime']
        self.assertEqual(full['last_timestamp_ns'], compact['last_timestamp_ns'])
        full['current']['nested']['value'] = 99
        self.assertEqual(playback.project_published(lambda current: current['nested']['value']), 1)
        self.assertEqual(playback.assess(force=True)['timestamp_ns'], full['last_timestamp_ns'])
        self.assertIsNone(playback.stop()['runtime']['current'])

    def test_invalid_transitions_do_not_read(self):
        r = self.runtime()
        for fn in (r.poll, r.step, r.pause, r.resume, r.assess):
            with self.assertRaises(RuntimeError): fn()
        r.start()
        for fn in (r.start, r.step, r.resume, r.assess):
            with self.assertRaises(RuntimeError): fn()
        r.pause()
        with self.assertRaises(RuntimeError): r.poll()
        self.assertEqual(self.sources[0].reads, 0)

    def test_eof_clears_live_and_closes_once(self):
        r = self.runtime(); r.start()
        for _ in range(3): r.poll()
        s = r.poll()
        self.assertEqual(s['state'], 'completed')
        self.assertEqual(s['last_timestamp_ns'], 1_000_000_000)
        self.assertEqual(s['processed_ticks'], 3)
        self.assertIsNone(s['current'])
        self.assertFalse(s['assessment_due'])
        with self.assertRaises(RuntimeError): r.assess()
        r.stop(); self.assertEqual(self.sources[0].closed, 1)

    def test_stop_idempotent(self):
        r = self.runtime(); r.start(); r.poll(); r.stop()
        self.assertIsNone(r.stop()['current'])
        self.assertEqual(r.state, RuntimeState.STOPPED)
        self.assertEqual(self.sources[0].closed, 1)

    def test_restart_resets_clock_counts_and_source(self):
        r = self.runtime(); r.start(); r.poll(); r.assess()
        old = r.mission
        s = r.restart(paused=True)
        self.assertNotEqual(old.clock_id, r.mission.clock_id)
        self.assertEqual(old.mission_id, r.mission.mission_id)
        self.assertEqual(self.sources[0].closed, 1)
        self.assertEqual(s['processed_ticks'], 0)
        self.assertIsNone(s['last_timestamp_ns'])
        self.assertFalse(s['assessment_due'])
        self.assertEqual(r.step()['last_timestamp_ns'], 0)

    def test_recorded_time_basis_and_provenance(self):
        for mode, expected in ((MissionMode.RECORDED_NAVIGATION, 'recorded_epoch_ns'),
                               (MissionMode.RECORDED_PERCEPTION, 'mission_relative_ns')):
            r = MissionRuntime(MissionDefinition('recorded', mode), self.factory)
            s = r.start()
            self.assertFalse(s['mission']['synthetic'])
            self.assertEqual(s['time_basis'], expected)
            r.stop()

    def test_epoch_elapsed_uses_first_decision(self):
        r = MissionRuntime(MissionDefinition('epoch', MissionMode.RECORDED_NAVIGATION),
                           lambda m: FixtureSource(m, (1_600_000_000_000_000_000, 1_600_000_000_000_000_001)))
        r.start(); self.assertEqual(r.poll()['elapsed_ns'], 0)
        self.assertEqual(r.poll()['elapsed_ns'], 1)

    def test_assessment_cadence_and_no_retained_report(self):
        r = self.runtime(); r.start(); r.poll()
        self.assertTrue(r.assessment_due)
        report = r.assess()
        self.assertEqual(report['timestamp_ns'], 0)
        self.assertEqual(report['assessment_status'], 'current_tick_only')
        self.assertFalse(r.assessment_due)
        self.assertEqual(r.assess()['data']['assessment_number'], 2)
        s = r.poll()
        self.assertFalse(s['assessment_due'])
        self.assertNotIn('preferred_candidate', json.dumps(s))
        r.poll(); self.assertTrue(r.assessment_due)

    def test_assess_while_paused(self):
        r = self.runtime(); r.start(paused=True); r.step()
        self.assertEqual(r.assess()['runtime_state'], 'paused')
        self.assertEqual(self.sources[0].reads, 1)

    def test_snapshot_mutation_cannot_change_runtime(self):
        r = self.runtime(); r.start(); s = r.poll()
        s['current']['nested']['value'] = 7
        self.sources[0].current.data['nested']['value'] = 9
        self.assertEqual(r.snapshot()['current']['nested']['value'], 1)

    def test_foreign_mission_rejected(self):
        r = self.runtime(); r.start(); r.poll()
        self.sources[0].override_sample = MissionSample(replace(r.mission, clock_id='foreign'), 1, {})
        s = r.poll()
        self.assertEqual(s['state'], 'failed')
        self.assertEqual(s['processed_ticks'], 1)
        self.assertIsNone(s['current'])
        self.assertEqual(self.sources[0].closed, 1)

    def test_nonadvancing_and_invalid_timestamps(self):
        for t in (0, -1, True, 1.5):
            r = self.runtime(); r.start(); r.poll()
            self.sources[-1].override_sample = MissionSample(r.mission, t, {})
            self.assertEqual(r.poll()['state'], 'failed')

    def test_nonfinite_payload_rejected(self):
        r = self.runtime(); r.start()
        self.sources[0].override_sample = MissionSample(r.mission, 0, {'nan': float('nan')})
        self.assertEqual(r.poll()['state'], 'failed')

    def test_nonserializable_payload_rejected(self):
        r = self.runtime(); r.start()
        self.sources[0].override_sample = MissionSample(r.mission, 0, {'object': object()})
        self.assertEqual(r.poll()['state'], 'failed')

    def test_nested_nonstring_mapping_keys_are_rejected(self):
        r = self.runtime(); r.start()
        self.sources[0].override_sample = MissionSample(r.mission, 0, {'items': ([{None: 'bad'}],)})
        failed = r.poll()
        self.assertEqual(failed['state'], 'failed')
        self.assertIn('mapping keys must be strings', failed['errors'][0]['message'])

    def test_integer_string_key_collision_in_assessment_is_rejected(self):
        r = self.runtime(); r.start(); r.poll()
        self.sources[0].override_report = MissionSample(r.mission, 0, {'nested': {1: 'numeric', '1': 'text'}})
        self.assertIsNone(r.assess())
        self.assertEqual(r.snapshot()['errors'][0]['stage'], 'assess')

    def test_payload_budget(self):
        r = self.runtime(max_tick_bytes=12); r.start()
        self.assertEqual(r.poll()['state'], 'failed')
        r = self.runtime(max_report_bytes=12); r.start(); r.poll()
        self.assertIsNone(r.assess())
        self.assertEqual(r.state, RuntimeState.FAILED)

    def test_stale_or_foreign_assessment_rejected(self):
        for wrong in ('time', 'mission'):
            r = self.runtime(); r.start(); r.poll(); r.poll()
            self.sources[-1].override_report = MissionSample(
                r.mission if wrong == 'time' else replace(r.mission, clock_id='foreign'),
                0 if wrong == 'time' else 500_000_000, {})
            self.assertIsNone(r.assess())
            self.assertEqual(r.snapshot()['errors'][0]['stage'], 'assess')
            self.assertIsNone(r.snapshot()['current'])

    def test_genuine_step35_report_identity_checked_inside_current_envelope(self):
        for mismatch in ('timestamp', 'clock', 'mission'):
            with self.subTest(mismatch=mismatch):
                r = self.runtime(); r.start(); r.poll(); current = r.poll()['last_timestamp_ns']
                mission = r.mission
                if mismatch == 'clock':
                    mission = replace(mission, clock_id='old-run')
                elif mismatch == 'mission':
                    mission = replace(mission, mission_id='other-mission')
                controller = MissionNavigation(mission)
                nav = decision(0 if mismatch == 'timestamp' else current)
                controller.advance(mission, nav, manual_return=True)
                report = controller.assess(mission, nav)
                self.assertEqual(report['assessment_status'], 'current_tick_only')
                self.sources[-1].override_report = MissionSample(r.mission, current, report)
                self.assertIsNone(r.assess())
                self.assertEqual(r.state, RuntimeState.FAILED)
                self.assertIsNone(r.snapshot()['current'])

    def test_current_step35_report_passes_adapter_and_runtime_validation(self):
        r = self.runtime(); r.start(); r.poll()
        controller = MissionNavigation(r.mission)
        nav = decision(0)
        controller.advance(r.mission, nav)
        report = controller.assess(r.mission, nav)
        validate_report_identity(report, mission=r.mission, timestamp_ns=0)
        self.sources[-1].override_report = MissionSample(r.mission, 0, report)
        self.assertEqual(r.assess()['data']['timestamp_ns'], 0)
        r.stop()

    def test_structured_report_contract_requires_its_own_exact_identity(self):
        r = self.runtime(); r.start()
        controller = MissionNavigation(r.mission)
        nav = decision(0)
        controller.advance(r.mission, nav)
        report = controller.assess(r.mission, nav)
        for field, value in (
            ('mission', None), ('mission', {**report['mission'], 'synthetic': 1}),
            ('timestamp_ns', False), ('timestamp_ns', 0.0), ('timestamp_ns', None),
        ):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                validate_report_identity({**report, field: value}, mission=r.mission, timestamp_ns=0)
        r.stop()

    def test_source_advance_exception(self):
        r = self.runtime(); r.start(); r.poll()
        self.sources[0].advance_error = OSError('read failed')
        s = r.poll()
        self.assertEqual(s['state'], 'failed')
        self.assertEqual(s['errors'][0]['stage'], 'advance')
        self.assertEqual(self.sources[0].closed, 1)

    def test_source_assessment_exception(self):
        r = self.runtime(); r.start(); r.poll()
        self.sources[0].assess_error = RuntimeError('assessment failed')
        self.assertIsNone(r.assess())
        self.assertEqual(r.state, RuntimeState.FAILED)
        self.assertEqual(self.sources[0].closed, 1)

    def test_factory_exception(self):
        def fail(_): raise OSError('missing data')
        r = MissionRuntime(self.definition, fail)
        s = r.start()
        self.assertEqual(s['state'], 'failed')
        self.assertEqual(s['errors'][0]['stage'], 'start')

    def test_cleanup_failure_blocks_reopen(self):
        r = self.runtime(); r.start()
        self.sources[0].close_error = OSError('close failed')
        s = r.restart()
        self.assertEqual(s['state'], 'failed')
        self.assertEqual(s['errors'][0]['stage'], 'close')
        self.assertEqual(len(self.sources), 1)
        with self.assertRaises(RuntimeError): r.start()
        r.stop(); self.assertEqual(self.sources[0].closed, 1)

    def test_primary_and_cleanup_errors_retained(self):
        r = self.runtime(); r.start()
        self.sources[0].advance_error = ValueError('advance failed')
        self.sources[0].close_error = OSError('close failed')
        self.assertEqual([e['stage'] for e in r.poll()['errors']], ['advance', 'close'])

    def test_processing_interrupt_closes_source_and_is_propagated(self):
        for operation in ('advance', 'assess'):
            with self.subTest(operation=operation):
                r = self.runtime(); r.start(); r.poll()
                source = self.sources[-1]
                interrupt = KeyboardInterrupt('processing interrupted')
                setattr(source, f'{operation}_error', interrupt)
                with self.assertRaises(KeyboardInterrupt) as raised:
                    (r.poll if operation == 'advance' else r.assess)()
                self.assertIs(raised.exception, interrupt)
                failed = r.snapshot()
                self.assertEqual(failed['state'], 'failed')
                self.assertEqual(failed['errors'][0]['stage'], operation)
                self.assertIsNone(failed['current'])
                self.assertFalse(failed['assessment_due'])
                self.assertFalse(failed['cleanup_uncertain'])
                self.assertEqual(source.closed, 1)
                self.assertEqual(r.restart()['state'], 'running')

    def test_close_interrupt_on_stop_or_eof_blocks_reopen(self):
        for close_at in ('stop', 'eof'):
            with self.subTest(close_at=close_at):
                def factory(mission):
                    source = FixtureSource(mission, (0,))
                    self.sources.append(source)
                    return source

                r = MissionRuntime(self.definition, factory)
                r.start(); r.poll()
                source = self.sources[-1]
                source.close_error = KeyboardInterrupt('cleanup interrupted')
                with self.assertRaises(KeyboardInterrupt):
                    (r.stop if close_at == 'stop' else r.poll)()
                failed = r.snapshot()
                self.assertEqual(failed['state'], 'failed')
                self.assertEqual([error['stage'] for error in failed['errors']], ['close'])
                self.assertIsNone(failed['current'])
                self.assertTrue(failed['cleanup_uncertain'])
                with self.assertRaises(RuntimeError):
                    r.restart()
                r.stop()
                self.assertEqual(source.closed, 1)

    def test_primary_and_cleanup_interrupts_are_both_recorded(self):
        r = self.runtime(); r.start(); r.poll()
        source = self.sources[0]
        source.advance_error = KeyboardInterrupt('primary interrupt')
        source.close_error = KeyboardInterrupt('cleanup interrupt')
        with self.assertRaises(KeyboardInterrupt) as raised:
            r.poll()
        self.assertIs(raised.exception, source.advance_error)
        self.assertEqual([error['message'] for error in r.snapshot()['errors']],
                         ['primary interrupt', 'cleanup interrupt'])
        self.assertTrue(r.snapshot()['cleanup_uncertain'])

    def test_cleanup_interrupt_propagates_after_ordinary_processing_error(self):
        r = self.runtime(); r.start()
        source = self.sources[0]
        source.advance_error = OSError('read failed')
        source.close_error = KeyboardInterrupt('cleanup interrupt')
        with self.assertRaises(KeyboardInterrupt) as raised:
            r.poll()
        self.assertIs(raised.exception, source.close_error)
        self.assertEqual([error['type'] for error in r.snapshot()['errors']], ['OSError', 'KeyboardInterrupt'])
        self.assertTrue(r.snapshot()['cleanup_uncertain'])

    def test_factory_interrupt_without_source_blocks_reopen(self):
        def fail(_):
            raise KeyboardInterrupt('construction interrupted')

        r = MissionRuntime(self.definition, fail)
        with self.assertRaises(KeyboardInterrupt):
            r.start()
        self.assertEqual(r.state, RuntimeState.FAILED)
        self.assertEqual(r.snapshot()['errors'][0]['stage'], 'start')
        self.assertTrue(r.snapshot()['cleanup_uncertain'])
        with self.assertRaises(RuntimeError):
            r.start()

    def test_invalid_config(self):
        for kw in ({'assessment_interval_ns': 0}, {'max_tick_bytes': True}, {'max_report_bytes': -1}):
            with self.assertRaises(ValueError): self.runtime(**kw)
        with self.assertRaises(ValueError): MissionDefinition(' ', MissionMode.SYNTHETIC)
        with self.assertRaises(TypeError): MissionDefinition('x', 'synthetic')


if __name__ == '__main__': unittest.main()
