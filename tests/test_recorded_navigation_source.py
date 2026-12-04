import json
import unittest
from dataclasses import replace
from unittest.mock import patch

import numpy as np

from src.acquisition.navigation_pipeline import NavigationPipeline
from src.navigation import (
    AdaptiveNavigationEngine, LidarImuExtrinsic, NavigationFailureInterval, NavigationFailureMode,
    NavigationHealthPipeline, OdometryStatus,
)
from src.rescue import MissionIdentity
from src.rescue.mission_navigation import MissionNavigation
from src.runtime import RecordedNavigationSource, create_recorded_navigation_runtime
from tests.test_adaptive_navigation import odometry_result
from tests.test_navigation_health import ORIGIN, make
from tests.test_recorded_fire_source import Sequence


TICK = 10_000_000
ORIGINAL = "newer_college_01"
EXTENDED = "newer_college_extended_12_23"


def frame(index, *, gps=True):
    relative = index * TICK
    now = ORIGIN + relative
    item = make(relative / 1e9, initializing=index == 0)
    xyz = np.random.default_rng(index).uniform(1., 6., (1200, 3))
    return replace(
        item, relative_timestamp_ns=relative, timestamp_ns=now,
        lidar=replace(item.lidar, coordinate_frame="os1_lidar", xyz=xyz, point_count=len(xyz),
                      timestamp_ns=now, relative_timestamp_ns=relative, zero_range_returns=0),
        gps=replace(item.gps, reading=replace(item.gps.reading, timestamp_ns=now,
                                             relative_timestamp_ns=relative)) if gps else None,
        previous_scan_timestamp_ns=None if index == 0 else now - TICK,
        imu_readings=tuple(replace(sample, timestamp_ns=now, relative_timestamp_ns=relative)
                           for sample in item.imu_readings),
    )


class FixtureOdometry:
    """Known poses around production health, adaptive, IMU and controller logic."""

    def __init__(self):
        self.segment = -1
        self.continuous = False

    def process(self, item):
        now = item.observation.timestamp_ns
        lidar = next(sensor for sensor in item.health.sensors if sensor.modality == "lidar")
        if item.observation.lidar is None or not lidar.reliability.effective_score:
            self.continuous = False
            return odometry_result(now, status=OdometryStatus.REJECTED, continuity=False)
        contiguous = self.continuous
        if not contiguous:
            self.segment += 1
        self.continuous = True
        transform = np.eye(4)
        transform[0, 3] = item.observation.relative_timestamp_ns / TICK
        return odometry_result(now, status=OdometryStatus.ACCEPTED if contiguous else OdometryStatus.INITIALIZED,
                               continuity=contiguous, segment=self.segment, pose=transform)


def engine():
    return AdaptiveNavigationEngine(odometry=FixtureOdometry(),
                                    extrinsic=LidarImuExtrinsic(np.eye(4), np.eye(4), "fixture"))


class RecordedNavigationTests(unittest.TestCase):
    def runtime(self, mission=ORIGINAL, *, intervals=(), inputs=None, close_error=None, cell_limit=4):
        cfg = {
            "mission_type": "navigation", "mission_id": mission, "provenance": "fixture",
            "paths": {"gps": "simulated.csv"} if mission == ORIGINAL else {},
        }
        acquisitions, engines = [], []

        def acquire(_):
            values = inputs if inputs is not None else (frame(i, gps=mission == ORIGINAL) for i in range(10))
            acquisitions.append(Sequence(values, close_error=close_error))
            return acquisitions[-1]

        def new_engine():
            engines.append(engine())
            return engines[-1]

        for patcher in (
            patch("src.runtime.navigation_source.load_config", return_value=cfg),
            patch("src.runtime.navigation_source.build_pipeline", side_effect=acquire),
            patch("src.runtime.navigation_source.AdaptiveNavigationEngine", side_effect=new_engine),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        r = create_recorded_navigation_runtime(f"{mission}.json", failure_intervals=intervals,
                                               display_cell_limit=cell_limit)
        self.addCleanup(r.stop)
        r.start()
        return r, acquisitions, engines

    def test_both_recorded_configuration_modes_and_gps_startup_absence(self):
        for mission, expected in ((ORIGINAL, "healthy"), (EXTENDED, "unavailable_before_healthy")):
            with self.subTest(mission=mission):
                r, acquisitions, _ = self.runtime(mission)
                tick = r.poll()
                data = tick["current"]
                self.assertEqual(tick["time_basis"], "recorded_epoch_ns")
                self.assertEqual(tick["last_timestamp_ns"], ORIGIN)
                self.assertEqual(data["relative_timestamp_ns"], 0)
                self.assertEqual(data["spatial_reference"]["mission"], tick["mission"])
                self.assertEqual(data["gps_status"], expected)
                self.assertEqual(data["gps_configured"], mission == ORIGINAL)
                self.assertFalse(data["return_requested"])
                self.assertEqual(acquisitions[0].reads, 1)
                self.assertEqual(data["navigation"]["active_sources"], ["lidar"])
                self.assertEqual(data["navigation"]["mode"], "lidar_only")
                self.assertNotIn("trajectory", data)
                self.assertNotIn("ray_space", data)
                r.stop()

    def test_epoch_precision_and_recorded_relative_origin(self):
        first = frame(2)
        second = replace(first, timestamp_ns=first.timestamp_ns + 1, relative_timestamp_ns=first.relative_timestamp_ns + 1,
                         lidar=None, gps=None, imu_readings=(), imu_availability="unavailable")
        r, _, _ = self.runtime(inputs=[first, second])
        self.assertEqual(r.poll()["elapsed_ns"], 0)
        tick = r.poll()
        self.assertEqual(tick["elapsed_ns"], 1)
        self.assertEqual(tick["last_timestamp_ns"], ORIGIN + 2 * TICK + 1)
        self.assertEqual(tick["current"]["relative_timestamp_ns"], 2 * TICK + 1)

    def test_duplicate_or_shifted_relative_clock_rejected(self):
        first = frame(0)
        second = replace(frame(1), relative_timestamp_ns=TICK - 1)
        for bad in (first, second):
            with self.subTest(stamp=bad.timestamp_ns):
                r, acquisitions, _ = self.runtime(inputs=[first, bad])
                r.poll()
                failed = r.poll()
                self.assertEqual(failed["processed_ticks"], 1)
                self.assertEqual(failed["state"], "failed")
                self.assertIsNone(failed["current"])
                self.assertEqual(acquisitions[0].closes, 1)
                r.stop()

    def test_assessments_bound_mapping_and_omit_unrelated_incidents(self):
        r, acquisitions, _ = self.runtime()
        tick = r.poll()
        report = r.assess()["data"]
        self.assertEqual(report["timestamp_ns"], tick["last_timestamp_ns"])
        self.assertEqual(report["spatial_reference"]["mission"], tick["mission"])
        self.assertEqual(report["rescue_snapshot"]["incidents"], [])
        self.assertEqual(report["rescue_snapshot"]["spatial_layers"], [])
        self.assertEqual(acquisitions[0].reads, 1)
        rays = report["ray_space"]
        self.assertTrue(rays["available"])
        self.assertEqual(rays["mission"], tick["mission"])
        self.assertTrue(rays["display_truncated"])
        for name in ("hit_cells", "ray_supported_cells"):
            self.assertLessEqual(len(rays[name]), 4)
            self.assertGreaterEqual(rays[f"{name}_count"], len(rays[name]))
        self.assertFalse(rays["confirmed_obstacle_coverage"])
        self.assertFalse(rays["confirmed_hazard_coverage"])
        self.assertNotIn('"xyz"', json.dumps(report, allow_nan=False))

    def test_gps_loss_after_healthy_latches_return_and_restart_resets_injection(self):
        interval = NavigationFailureInterval("gps", NavigationFailureMode.UNAVAILABLE, TICK, 2 * TICK)
        r, acquisitions, engines = self.runtime(intervals=(interval,))
        first = r.poll()
        lost = r.poll()["current"]
        self.assertEqual(lost["gps_status"], "lost_after_healthy")
        self.assertEqual(lost["return_trigger"], "gps_failure")
        self.assertEqual(lost["failure_injection"]["active"], [["gps", "unavailable"]])
        self.assertEqual(lost["navigation"]["mode"], "lidar_only")
        self.assertTrue(r.poll()["current"]["return_requested"])
        r.cancel_return()
        r.restart(paused=True)
        fresh = r.step()
        self.assertNotEqual(fresh["mission"]["clock_id"], first["mission"]["clock_id"])
        self.assertEqual(fresh["current"]["gps_status"], "healthy")
        self.assertFalse(fresh["current"]["return_requested"])
        self.assertEqual(fresh["current"]["failure_injection"]["active"], [])
        self.assertIsNone(fresh["pending_return_control"])
        self.assertEqual(acquisitions[0].closes, 1)
        self.assertIsNot(engines[0], engines[1])
        self.assertEqual(r.assess()["data"]["trajectory"]["waypoints"][0]["waypoint_id"], 0)

    def test_lidar_loss_uses_gps_and_total_outage_abstains_then_resets_segment(self):
        intervals = [NavigationFailureInterval("lidar", NavigationFailureMode.UNAVAILABLE, TICK, 3 * TICK)]
        intervals.extend(NavigationFailureInterval(modality, NavigationFailureMode.UNAVAILABLE, 2 * TICK, 3 * TICK)
                         for modality in ("gps", "imu"))
        r, _, _ = self.runtime(intervals=intervals)
        before = r.poll()["current"]["navigation"]["state"]
        fallback = r.poll()["current"]
        self.assertIn("gps", fallback["navigation"]["active_sources"])
        self.assertEqual(fallback["navigation"]["state"]["position_frame"], "gps_frame")
        self.assertIsNone(fallback["scan"])
        self.assertIsNone(r.assess()["data"]["ray_space"])
        unavailable = r.poll()["current"]
        self.assertEqual(unavailable["navigation"]["mode"], "unavailable")
        self.assertIsNone(unavailable["navigation"]["state"]["position_m"])
        self.assertIsNone(unavailable["navigation"]["state"]["orientation"])
        self.assertIsNone(unavailable["spatial_reference"])
        for _ in range(3):
            after = r.poll()["current"]["navigation"]["state"]
            if after["segment"] is not None:
                break
        self.assertNotEqual(after["segment"], before["segment"])
        self.assertIsNotNone(after["segment"])
        self.assertFalse(after["continuity"])

    def test_gps_free_lidar_outage_only_has_bounded_orientation_fallback(self):
        stop = 640_000_000
        interval = NavigationFailureInterval("lidar", NavigationFailureMode.UNAVAILABLE, 2 * TICK, stop)
        r, _, _ = self.runtime(EXTENDED, inputs=[frame(i, gps=False) for i in range(63)],
                               intervals=(interval,))
        r.poll()
        r.poll()
        fallback = r.poll()["current"]["navigation"]
        self.assertEqual(fallback["state"]["orientation_kind"], "predicted")
        self.assertIsNone(fallback["state"]["position_m"])
        for _ in range(60):
            tail = r.poll()["current"]["navigation"]
        self.assertEqual(tail["mode"], "unavailable")
        self.assertIsNone(tail["state"]["orientation"])

    def test_manual_return_cancel_are_tick_controls_and_invalidate_assessment(self):
        r, acquisitions, _ = self.runtime(EXTENDED)
        r.poll()
        self.assertEqual(r.request_return()["pending_return_control"], "request")
        self.assertFalse(r.assessment_due)
        with self.assertRaisesRegex(RuntimeError, "pending return control"):
            r.assess()
        self.assertEqual(acquisitions[0].reads, 1)
        self.assertEqual(r.poll()["current"]["return_trigger"], "manual")
        route = r.assess()["data"]["original_route"]
        self.assertEqual(route["status"], "partial_segment_candidate")
        self.assertEqual(r.cancel_return()["pending_return_control"], "cancel")
        with self.assertRaises(RuntimeError):
            r.assess()
        r.poll()
        report = r.assess()["data"]
        self.assertIsNone(report["original_route"])
        self.assertIsNone(report["preferred_candidate"])
        self.assertFalse(report["return_requested"])

    def test_controller_stale_and_foreign_report_cannot_be_rewrapped(self):
        for foreign in (False, True):
            with self.subTest(foreign=foreign):
                r, acquisitions, _ = self.runtime()
                first = r.poll()
                old = r.assess()["data"]
                if foreign:
                    old["mission"]["clock_id"] = "old-run"
                    self.assertEqual(old["timestamp_ns"], first["last_timestamp_ns"])
                else:
                    r.poll()
                with patch.object(MissionNavigation, "assess", return_value=old):
                    self.assertIsNone(r.assess())
                self.assertEqual(r.state.value, "failed")
                self.assertEqual(r.snapshot()["errors"][0]["stage"], "assess")
                self.assertEqual(acquisitions[0].closes, 1)

    def test_old_live_sample_rejected_before_assessing_latest_decision(self):
        identity = MissionIdentity(ORIGINAL, "navigation-test")
        pipeline = NavigationHealthPipeline(Sequence([frame(0), frame(1)]))
        s = RecordedNavigationSource(identity, pipeline, engine(), MissionNavigation(identity),
                                     gps_configured=True, provenance="fixture")
        self.addCleanup(s.close)
        first = s.advance()
        latest = s.advance()
        with self.assertRaisesRegex(ValueError, "exact current sample"):
            s.assess(first)
        self.assertEqual(s.assess(latest).timestamp_ns, latest.timestamp_ns)

    def test_current_report_cannot_carry_stale_return_validation(self):
        r, _, _ = self.runtime()
        r.request_return()
        r.poll()
        report = r.assess()["data"]
        old = report["original_impact"]["validation"]
        old["timestamp_ns"] -= 1
        with patch.object(MissionNavigation, "assess", return_value=report):
            self.assertIsNone(r.assess())
        self.assertIn("Route validation timestamp mismatch", r.snapshot()["errors"][0]["message"])

    def test_eof_and_interrupted_advance_cleanup(self):
        for failure in (None, KeyboardInterrupt("read interrupted"), OSError("read failed")):
            with self.subTest(failure=failure):
                r, acquisitions, _ = self.runtime(inputs=[frame(0), failure])
                r.poll()
                if isinstance(failure, KeyboardInterrupt):
                    with self.assertRaises(KeyboardInterrupt):
                        r.poll()
                else:
                    r.poll()
                state = r.snapshot()
                self.assertEqual(state["state"], "completed" if failure is None else "failed")
                self.assertIsNone(state["current"])
                r.stop()
                self.assertEqual(acquisitions[0].closes, 1)

    def test_eager_navigation_eof_cleanup_failure_reaches_runtime(self):
        lidar, imu = Sequence(), Sequence()
        lidar.origin_ns = ORIGIN
        lidar.calibration = ()
        lidar.provenance = {}
        gps = Sequence(close_error=KeyboardInterrupt("GPS close interrupted"))
        with (patch("src.acquisition.navigation_pipeline.LidarSensor", return_value=lidar),
              patch("src.acquisition.navigation_pipeline.ImuSensor", return_value=imu),
              patch("src.acquisition.navigation_pipeline.GpsSensor", return_value=gps)):
            acquisition = NavigationPipeline("lidar", "imu", gps_path="gps")
        with (patch("src.runtime.navigation_source.load_config", return_value={
                  "mission_type": "navigation", "mission_id": ORIGINAL, "provenance": "fixture", "paths": {"gps": "gps"},
              }), patch("src.runtime.navigation_source.build_pipeline", return_value=acquisition),
              patch("src.runtime.navigation_source.AdaptiveNavigationEngine", side_effect=engine)):
            r = create_recorded_navigation_runtime()
            r.start()
        with self.assertRaises(KeyboardInterrupt):
            r.poll()
        self.assertEqual([gps.closes, imu.closes, lidar.closes], [1, 1, 1])
        self.assertTrue(r.snapshot()["cleanup_uncertain"])
        with self.assertRaises(RuntimeError):
            r.restart()


if __name__ == "__main__":
    unittest.main()
