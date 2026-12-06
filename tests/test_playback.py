import json
import unittest
from unittest.mock import patch

from src.runtime import MissionDefinition, MissionMode, MissionRuntime, PlaybackController, browser_payload
from tests.test_mission_runtime import FixtureSource


SECOND = 1_000_000_000
EPOCH = 1_583_836_591_182_590_977


class Clock:
    now = 0

    def __call__(self):
        return self.now


class PlaybackTests(unittest.TestCase):
    def setup_playback(self, speed=1, stamps=(EPOCH, EPOCH + SECOND, EPOCH + 2 * SECOND), **options):
        clock = Clock()
        sources = []

        def factory(identity):
            source = FixtureSource(identity, times=stamps)
            sources.append(source)
            return source

        runtime = MissionRuntime(MissionDefinition("recorded", MissionMode.RECORDED_NAVIGATION), factory)
        playback = PlaybackController(runtime, speed=speed, clock=clock, **options)
        self.addCleanup(playback.stop)
        return playback, clock, sources

    def test_bounded_catchup_respects_minimum_spacing_and_staged_isolation(self):
        playback, clock, sources = self.setup_playback(bounded_catchup=True)
        playback.start()
        playback.poll()
        clock.now = 2 * SECOND
        self.assertEqual(playback.poll()["last_release_lag_ns"], SECOND)
        self.assertEqual(playback.poll()["wait_ns"], 800_000_000)
        self.assertIsNone(playback.assess(force=True))
        clock.now += 800_000_000
        self.assertEqual(playback.poll()["runtime"]["last_timestamp_ns"], EPOCH + 2 * SECOND)
        self.assertEqual(sources[0].reads, 3)

    def test_ignite_catchup_floor_keeps_scheduled_sample_unacquired_until_due(self):
        playback, clock, sources = self.setup_playback(bounded_catchup=True, catchup_floor_percent=25)
        playback.start()
        source = sources[0]
        source.next_decision_timestamp_ns = lambda: EPOCH + source.reads * SECOND if source.reads < 3 else None
        playback.poll()
        clock.now = 2 * SECOND
        self.assertEqual(playback.poll()['wait_ns'], SECOND // 4)
        self.assertEqual(source.reads, 2)
        self.assertEqual(playback.assess(force=True)['timestamp_ns'], EPOCH + SECOND)
        clock.now += SECOND // 4
        self.assertEqual(playback.poll()['runtime']['last_timestamp_ns'], EPOCH + 2 * SECOND)

    def test_batch_stops_at_assessment_boundary_and_has_fixed_tick_cap(self):
        stamps = [EPOCH + i * 250_000_000 for i in range(20)]
        p, _, sources = self.setup_playback(None, stamps, bounded_catchup=True)
        with patch("src.runtime.playback.monotonic_ns", return_value=0):
            p.start()
            self.assertEqual(p.poll(compact=True, batch=True)["runtime"]["processed_ticks"], 1)
            self.assertEqual(p.assess()["timestamp_ns"], EPOCH)
            due = p.poll(compact=True, batch=True)
            self.assertEqual(due["runtime"]["last_timestamp_ns"], EPOCH + SECOND)
            self.assertTrue(due["assessment_due"])
            self.assertEqual(sources[0].reads, 5)
            self.assertEqual(p.poll(compact=True, batch=True)["runtime"]["processed_ticks"], 6)
            self.assertEqual(p.assess()["timestamp_ns"], stamps[5])

    def test_paced_batch_keeps_staged_tick_private_across_pause_and_step(self):
        p, clock, sources = self.setup_playback(bounded_catchup=True)
        p.start()
        p.poll(compact=True, batch=True)
        p.assess()
        staged = p.poll(compact=True, batch=True)
        self.assertEqual(staged["wait_ns"], SECOND)
        self.assertEqual(staged["runtime"]["last_timestamp_ns"], EPOCH)
        self.assertIsNone(p.assess(force=True))
        self.assertEqual(p.pause()["runtime"]["last_timestamp_ns"], EPOCH)
        self.assertEqual(p.step()["runtime"]["last_timestamp_ns"], EPOCH + SECOND)
        self.assertEqual(sources[0].reads, 2)

    def test_scheduled_wait_leaves_visible_sample_available_to_forced_paused_assessment(self):
        for optimized in (False, True):
            with self.subTest(optimized=optimized):
                p, clock, sources = self.setup_playback(bounded_catchup=optimized)
                p.start()
                source = sources[0]
                source.next_decision_timestamp_ns = lambda: EPOCH + source.reads * SECOND if source.reads < 3 else None
                try:
                    first = p.poll(compact=True, batch=True)
                    self.assertEqual(first["runtime"]["last_timestamp_ns"], EPOCH)
                    self.assertEqual(p.assess()["timestamp_ns"], EPOCH)
                    self.assertEqual(p.poll(compact=True, batch=True)["wait_ns"], SECOND)
                    self.assertEqual(source.reads, 1)
                    paused = p.pause()
                    self.assertIsNone(paused["assessment_blocked_reason"])
                    self.assertFalse(paused["assessment_due"])
                    for _ in range(2):
                        report = p.assess(force=True)
                        self.assertEqual(report["timestamp_ns"], EPOCH)
                        self.assertEqual(report["mission"], paused["runtime"]["mission"])
                        self.assertEqual(report["assessment_revision"], paused["assessment_revision"])
                    self.assertEqual(p.status(compact=True)["runtime"], {**paused["runtime"], "current": {}})
                    self.assertEqual(source.reads, 1)
                    self.assertEqual(source.assessed, 3)
                    p.resume()
                    clock.now += SECOND
                    self.assertEqual(p.poll()["runtime"]["last_timestamp_ns"], EPOCH + SECOND)
                finally:
                    del source.next_decision_timestamp_ns

    def test_batch_budget_yields_for_stop_and_eof_clears_evidence(self):
        p, _, sources = self.setup_playback(None, (EPOCH, EPOCH + 1, EPOCH + 2), bounded_catchup=True)
        p.start()
        p.poll()
        p.assess()
        with patch("src.runtime.playback.monotonic_ns", side_effect=(0, 60_000_000)):
            self.assertEqual(p.poll(compact=True, batch=True)["runtime"]["processed_ticks"], 2)
        self.assertEqual(p.stop()["runtime"]["state"], "stopped")
        self.assertEqual(sources[0].reads, 2)
        p.restart()
        p.poll()
        p.assess()
        with patch("src.runtime.playback.monotonic_ns", return_value=0):
            end = p.poll(compact=True, batch=True)["runtime"]
        self.assertEqual(end["state"], "completed")
        self.assertEqual(end["processed_ticks"], 3)
        self.assertIsNone(end["current"])
        self.assertEqual(sources[1].closed, 1)

    def test_supported_speeds_hold_early_ticks_at_exact_source_times(self):
        for speed in (.5, 1, 2, 4):
            with self.subTest(speed=speed):
                playback, clock, sources = self.setup_playback(speed)
                playback.start()
                first = playback.poll()["runtime"]
                self.assertEqual(first["last_timestamp_ns"], EPOCH)
                staged = playback.poll()
                period = int(SECOND / speed)
                self.assertEqual(staged["wait_ns"], period)
                self.assertEqual(staged["runtime"], first)
                clock.now = period - 1
                self.assertEqual(playback.poll()["wait_ns"], 1)
                self.assertEqual(sources[0].reads, 2)
                clock.now += 1
                result = playback.poll()
                self.assertEqual(result["runtime"]["last_timestamp_ns"], EPOCH + SECOND)
                self.assertEqual(result["achieved_speed"], speed)

    def test_pause_resume_reanchors_an_already_staged_tick(self):
        playback, clock, sources = self.setup_playback()
        playback.start()
        playback.poll()
        playback.poll()
        clock.now = SECOND // 2
        self.assertEqual(playback.pause()["runtime"]["last_timestamp_ns"], EPOCH)
        clock.now = 5 * SECOND
        self.assertEqual(playback.resume()["wait_ns"], SECOND)
        self.assertEqual(playback.poll()["runtime"]["last_timestamp_ns"], EPOCH)
        clock.now += SECOND
        self.assertEqual(playback.poll()["runtime"]["last_timestamp_ns"], EPOCH + SECOND)
        self.assertEqual(sources[0].reads, 2)

    def test_speed_change_reanchors_and_unpaced_releases_without_wait(self):
        playback, clock, _ = self.setup_playback()
        playback.start()
        playback.poll()
        playback.poll()
        clock.now = SECOND // 2
        self.assertEqual(playback.set_speed(4)["wait_ns"], SECOND // 4)
        clock.now += SECOND // 4
        self.assertEqual(playback.poll()["achieved_speed"], 4)
        playback.set_speed(None)
        tick = playback.poll()
        self.assertEqual(tick["runtime"]["last_timestamp_ns"], EPOCH + 2 * SECOND)
        self.assertIsNone(tick["last_release_lag_ns"])
        with self.assertRaises(ValueError):
            playback.set_speed(True)

    def test_step_consumes_staged_tick_while_paused_without_new_read(self):
        playback, _, sources = self.setup_playback()
        playback.start()
        playback.poll()
        playback.poll()
        playback.pause()
        result = playback.step()
        self.assertEqual(result["runtime"]["state"], "paused")
        self.assertEqual(result["runtime"]["last_timestamp_ns"], EPOCH + SECOND)
        self.assertEqual(sources[0].reads, 2)

    def test_slow_source_reports_lag_and_avoids_catch_up(self):
        playback, clock, sources = self.setup_playback(speed=2)
        playback.start()
        playback.poll()
        read = sources[0].advance

        def slow():
            clock.now += SECOND
            return read()

        sources[0].advance = slow
        result = playback.poll()
        self.assertEqual(result["achieved_speed"], 1)
        self.assertEqual(result["last_release_lag_ns"], SECOND // 2)
        sources[0].advance = read
        self.assertEqual(playback.poll()["wait_ns"], SECOND // 2)

    def test_assessment_cadence_force_invalidate_and_staging_isolation(self):
        playback, clock, sources = self.setup_playback()
        playback.start()
        self.assertIsNone(playback.assess())
        self.assertTrue(playback.poll()["assessment_due"])
        self.assertEqual(playback.assess()["timestamp_ns"], EPOCH)
        self.assertIsNone(playback.assess())
        self.assertIsNotNone(playback.assess(force=True))
        rev = playback.invalidate_assessment()["assessment_revision"]
        self.assertEqual(playback.assess()["assessment_revision"], rev)
        self.assertIsNone(playback.assess())
        playback.poll()
        self.assertIsNone(playback.assess(force=True))
        self.assertEqual(sources[0].assessed, 3)
        clock.now = SECOND
        self.assertTrue(playback.poll()["assessment_due"])
        self.assertEqual(playback.assess()["timestamp_ns"], EPOCH + SECOND)
        self.assertNotIn("preferred_candidate", json.dumps(playback.status()))

    def test_eof_closes_and_restart_resets_clock_and_metrics(self):
        playback, _, sources = self.setup_playback(None, (EPOCH,))
        mission = playback.start()["runtime"]["mission"]
        playback.poll()
        playback.assess()
        eof = playback.poll()
        self.assertEqual(eof["runtime"]["state"], "completed")
        self.assertIsNone(eof["runtime"]["current"])
        self.assertIsNone(playback.assess(force=True))
        restarted = playback.restart(paused=True)
        self.assertNotEqual(restarted["runtime"]["mission"], mission)
        self.assertEqual(restarted["assessment_count"], 0)
        self.assertEqual(playback.step()["runtime"]["last_timestamp_ns"], EPOCH)
        self.assertEqual(sources[0].closed, 1)

    def test_stop_hides_unpublished_tick_even_on_repeat_and_restart(self):
        playback, _, sources = self.setup_playback()
        playback.start()
        playback.poll()
        playback.poll()
        for _ in range(2):
            terminal = playback.stop()["runtime"]
            self.assertEqual((terminal["last_timestamp_ns"], terminal["processed_ticks"]), (EPOCH, 1))
            self.assertIsNone(terminal["current"])
        playback.restart()
        self.assertEqual(playback.poll()["runtime"]["last_timestamp_ns"], EPOCH)
        self.assertEqual(sources[0].closed, 1)

    def test_processing_failure_and_interrupt_preserve_runtime_cleanup(self):
        for error in (OSError("read failed"), KeyboardInterrupt("interrupted")):
            with self.subTest(error=error):
                playback, _, sources = self.setup_playback()
                playback.start()
                playback.poll()
                sources[0].advance_error = error
                if isinstance(error, KeyboardInterrupt):
                    with self.assertRaises(KeyboardInterrupt):
                        playback.poll()
                else:
                    playback.poll()
                self.assertEqual(playback.status()["runtime"]["state"], "failed")
                self.assertEqual(sources[0].closed, 1)

    def test_browser_transport_preserves_exact_nested_epoch_integers(self):
        data = {"timestamp_ns": EPOCH, "relative_timestamp_ns": 1, "tick": 2,
                "items": [{"source_timestamps_ns": (EPOCH, EPOCH + 1), "age_ns": None}]}
        encoded = browser_payload(data)
        self.assertEqual(encoded["items"][0]["source_timestamps_ns"], [str(EPOCH), str(EPOCH + 1)])
        self.assertEqual(int(encoded["timestamp_ns"]), EPOCH)
        self.assertEqual(encoded["relative_timestamp_ns"], "1")
        self.assertEqual(encoded["tick"], 2)
        self.assertIsNone(encoded["items"][0]["age_ns"])
        self.assertEqual(data["timestamp_ns"], EPOCH)

    def test_reentrant_poll_is_rejected_before_second_source_read(self):
        playback, _, sources = self.setup_playback()
        playback.start()
        read = sources[0].advance

        def nested():
            with self.assertRaisesRegex(RuntimeError, "operation is in progress"):
                playback.poll()
            return read()

        sources[0].advance = nested
        self.assertEqual(playback.poll()["runtime"]["processed_ticks"], 1)
        self.assertEqual(sources[0].reads, 1)


if __name__ == "__main__":
    unittest.main()
