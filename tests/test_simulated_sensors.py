import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from src.simulation import FacilityEnvironment, SimulatedSensors
from src.simulation.sensors import MODALITIES


NS = 1_000_000_000
ROOT = Path(__file__).resolve().parents[1] / "config/simulation"


def by_modality(poll):
    return {entry.modality: entry for entry in poll.latest}


class SimulatedSensorsTests(unittest.TestCase):
    def config(self, modify):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        settings = json.loads((ROOT / "sensors_37b.json").read_text(encoding="utf-8"))
        modify(settings)
        path = Path(directory.name) / "sensors.json"
        path.write_text(json.dumps(settings), encoding="utf-8")
        return path

    def zero_noise(self, config):
        for sensor in config["sensors"].values():
            sensor["noise_std"] = 0

    def test_independent_rates_and_exact_fractional_schedule(self):
        def fractional(config):
            config["sensors"]["rgb"]["rate_hz"] = 7.5

        sensors = SimulatedSensors(config_path=self.config(fractional))
        updates = sensors.poll(NS).updates
        rgb = [d.measurement.timestamp_ns for d in updates if d.modality == "rgb"]
        self.assertEqual(rgb, [i * 2 * NS // 15 for i in range(8)])
        self.assertEqual(sum(d.modality == "imu" for d in updates), 101)
        self.assertEqual(sum(d.modality == "gps" for d in updates), 6)
        self.assertEqual({d.modality for d in updates}, set(MODALITIES))
        self.assertEqual(len({d.sensor_id for d in updates}), 8)
        self.assertEqual(sensors.next_sample_ns(), NS + 10_000_000)

    def test_batch_and_incremental_poll_give_identical_noisy_measurements(self):
        def positions(updates):
            return [(d.measurement.measurement_id, d.measurement.payload.position_m)
                    for d in updates if d.modality == "gps"]

        a, b = SimulatedSensors(), SimulatedSensors()
        batch = positions(a.poll(NS).updates)
        incremental = []
        while (stamp := b.next_sample_ns()) <= NS:
            incremental.extend(positions(b.poll(stamp).updates))
        self.assertEqual(batch, incremental)
        self.assertNotEqual(batch[0][1], FacilityEnvironment().snapshot().drone.position_m)
        self.assertEqual(by_modality(a.poll(NS))["gps"].measurement.payload.coordinate_frame, "facility_z_up")
        self.assertEqual(by_modality(a.poll(NS))["gps"].measurement.position_origin, "gps_antenna_body_origin")

    def test_repeated_poll_preserves_sample_and_rejects_rewind(self):
        s = SimulatedSensors()
        first = by_modality(s.poll(0))["rgb"]
        later = s.poll(1)
        repeated = by_modality(later)["rgb"]
        self.assertEqual(later.updates, ())
        self.assertFalse(repeated.is_new)
        self.assertEqual(repeated.decision_timestamp_ns, 1)
        self.assertIs(first.measurement, repeated.measurement)
        self.assertEqual(repeated.measurement.timestamp_ns, 0)
        with self.assertRaises(ValueError):
            s.poll(0)

    def test_rgb_uses_visibility_and_does_not_expose_targets_or_truth(self):
        frame = FacilityEnvironment().snapshot()
        self.assertTrue(frame.line_of_sight(frame.drone.position_m, frame.people[1].position_m))
        self.assertFalse(frame.line_of_sight(frame.drone.position_m, frame.people[0].position_m))
        poll = SimulatedSensors().poll(0)
        rgb = by_modality(poll)["rgb"].measurement.payload
        visible, = rgb.detections
        self.assertEqual(visible.label, "person")
        self.assertEqual(visible.model_provenance["model"], "geometric_visibility_proxy")
        self.assertTrue(all(0 <= x <= 1 for x in visible.bbox_xyxy))
        # Measurements contain neither target identity nor private scenario data.
        self.assertNotIn("worker_", repr(poll))
        self.assertNotIn("fallen_pallets", repr(poll))
        self.assertNotIn("GroundTruthFrame", repr(poll))
        self.assertEqual(by_modality(poll)["audio"].measurement.payload, ())
        self.assertEqual(by_modality(poll)["thermal"].measurement.payload, ())

    def test_lidar_returns_only_first_surface_in_body_frame(self):
        cfg = self.config(self.zero_noise)
        actual = by_modality(SimulatedSensors(config_path=cfg).poll(0))["lidar"].measurement.payload
        frame = FacilityEnvironment().snapshot()
        self.assertGreater(len(actual.xyz), 0)
        self.assertLessEqual(len(actual.xyz), 180)
        self.assertEqual(actual.coordinate_frame, "os1_lidar")
        for bearing in actual.xyz:
            length = float(np.linalg.norm(bearing))
            hit = frame.raycast(frame.drone.position_m, bearing, length + 1.e-5)
            self.assertIsNotNone(hit)
            self.assertAlmostEqual(hit.distance_m, length, places=5)
        with self.assertRaises(ValueError):
            actual.xyz.flags.writeable = True

    def test_imu_specific_force_and_angular_velocity_conventions(self):
        def sparse(config):
            self.zero_noise(config)
            for sensor in config["sensors"].values():
                sensor["rate_hz"] = 1

        s = SimulatedSensors(config_path=self.config(sparse))
        initial = by_modality(s.poll(0))["imu"].measurement.payload
        np.testing.assert_allclose(initial.acceleration_m_s2, (0., 0., 9.80665))
        t = 20 * NS
        observation = by_modality(s.poll(t))["imu"].measurement.payload
        drone = FacilityEnvironment().advance_to(t).drone
        expected = np.asarray(drone.rotation_world_from_body).T @ (
            np.array(drone.acceleration_world_m_s2) + (0., 0., 9.80665))
        np.testing.assert_allclose(observation.acceleration_m_s2, expected)
        np.testing.assert_allclose(observation.angular_velocity_rad_s, drone.angular_velocity_body_rad_s)

    def test_freeze_blackout_dropout_noise_and_recovery(self):
        def failures(config):
            config["failures"] = [
                {"modality": "rgb", "mode": mode, "start_ns": i*100_000_000, "end_ns": (i+1)*100_000_000}
                for i, mode in enumerate(("frozen", "blackout", "unavailable", "noise"), 1)
            ]

        s = SimulatedSensors(config_path=self.config(failures))
        original = by_modality(s.poll(0))["rgb"].measurement
        freeze, blackout, dropout, noisy, restored = [
            by_modality(s.poll(i*100_000_000))["rgb"] for i in range(1, 6)
        ]
        self.assertIs(freeze.measurement, original)
        self.assertEqual(freeze.status, "frozen")
        self.assertFalse(freeze.is_new)
        self.assertEqual(blackout.measurement.payload.status, "unavailable")
        self.assertEqual(blackout.measurement.content_revision, "blackout")
        self.assertIsNone(dropout.measurement)
        self.assertEqual(noisy.measurement.content_revision, "noise")
        self.assertNotEqual(noisy.measurement.measurement_id, original.measurement_id)
        self.assertTrue(restored.restored)
        self.assertFalse(by_modality(s.poll(500_000_000))["rgb"].restored)

    def test_no_samples_from_future_and_over_budget_does_not_consume(self):
        s = SimulatedSensors(max_poll_updates=8)
        with self.assertRaisesRegex(ValueError, "budget"):
            s.poll(NS)
        self.assertEqual(s.next_sample_ns(), 0)
        first = s.poll(0)
        self.assertEqual(len(first.updates), 8)
        next_poll = s.poll(15_000_000)
        self.assertEqual(len(next_poll.updates), 1)
        self.assertEqual(next_poll.updates[0].measurement.timestamp_ns, 10_000_000)
        self.assertTrue(all(d.measurement.timestamp_ns <= next_poll.timestamp_ns for d in next_poll.latest))

    def test_numeric_sensor_models_sample_local_current_regions(self):
        cfg = json.loads((ROOT / "industrial_fire_37a.json").read_text(encoding="utf-8"))
        for region in cfg["regions"]:
            if region["kind"] in ("gas", "temperature"):
                region["bounds_m"] = [[1., 2., 1.], [3., 4., 3.]]
                region["schedule"] = [[0, 31 if region["kind"] == "gas" else 48]]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "facility.json"
            path.write_text(json.dumps(cfg), encoding="utf-8")
            poll = SimulatedSensors(FacilityEnvironment(path), config_path=self.config(self.zero_noise)).poll(0)
        self.assertEqual(by_modality(poll)["gas"].measurement.payload.measurements["co_ppm"], 31)
        self.assertEqual(by_modality(poll)["temperature"].measurement.payload.measurements["temperature_c"], 48)

    def test_optical_and_acoustic_cues_follow_current_fire_state(self):
        cfg = json.loads((ROOT / "industrial_fire_37a.json").read_text(encoding="utf-8"))
        for region in cfg["regions"]:
            if region["kind"] in ("fire", "temperature"):
                region["bounds_m"] = [[4., 2., 1.], [5., 4., 3.]]
                values = (0, 0.8) if region["kind"] == "fire" else (24, 48)
                region["schedule"] = [[0, values[0]], [NS, values[1]]]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "facility.json"
            path.write_text(json.dumps(cfg), encoding="utf-8")
            s = SimulatedSensors(FacilityEnvironment(path), config_path=self.config(self.zero_noise))
            before, after = (by_modality(s.poll(t)) for t in (0, NS))

        def payload(deliveries, modality):
            return deliveries[modality].measurement.payload

        self.assertEqual({d.label for d in payload(before, "rgb").detections}, {"person"})
        self.assertEqual(payload(before, "thermal"), ())
        self.assertEqual(payload(before, "audio"), ())
        self.assertTrue({"fire", "smoke"} <= {d.label for d in payload(after, "rgb").detections})
        hot, = payload(after, "thermal")
        self.assertLess(24, hot.apparent_temperature_c)
        self.assertLess(hot.apparent_temperature_c, 48)
        self.assertEqual([d.category for d in payload(after, "audio")], ["fire_crackle"])

    def test_overlapping_failure_intervals_rejected(self):
        def overlaps(config):
            interval = {"modality": "imu", "mode": "noise", "start_ns": 0, "end_ns": NS}
            config["failures"] = [interval, dict(interval)]
        with self.assertRaisesRegex(ValueError, "overlap"):
            SimulatedSensors(config_path=self.config(overlaps))


if __name__ == "__main__":
    unittest.main()
