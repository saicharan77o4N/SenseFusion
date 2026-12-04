import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from src.simulation import FacilityEnvironment


NS = 1_000_000_000
CONFIG = Path(__file__).resolve().parents[1] / "config/simulation/industrial_fire_37a.json"


class FacilityEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.env = FacilityEnvironment()

    def test_json_snapshot_has_no_future_geometry_or_schedule(self):
        data = json.loads(json.dumps(self.env.snapshot().to_dict(), allow_nan=False))
        self.assertEqual(data["provenance"], "simulation_ground_truth")
        self.assertEqual(data["bounds"]["maximum_m"], [20, 12, 6])
        self.assertEqual({x["kind"] for x in data["openings"]}, {"entrance", "exit"})
        for hidden in ("schedule", "trajectory", "fallen_pallets", "east_gas"):
            self.assertNotIn(hidden, json.dumps(data))

    def test_deterministic_state_and_seeded_streams(self):
        stream = self.env.random_stream(3).normal(size=8)
        np.testing.assert_array_equal(stream, FacilityEnvironment().random_stream(3).normal(size=8))
        self.assertFalse(np.array_equal(stream, self.env.random_stream(4).normal(size=8)))
        self.assertEqual(self.env.advance_to(19*NS), FacilityEnvironment().advance_to(19*NS))

    def test_clock_rejects_invalid_rewind_and_after_end(self):
        self.env.advance_to(NS)
        for stamp in (0, True, 1.5, 51*NS):
            with self.subTest(stamp=stamp), self.assertRaises(ValueError):
                self.env.advance_to(stamp)
        self.assertEqual(self.env.snapshot().timestamp_ns, NS)

    def test_kinematics_agree_with_finite_differences(self):
        t, step = 20*NS, 100_000
        a, b, c = (self.env.advance_to(stamp).drone for stamp in (t-step, t, t+step))
        scale = NS/(2*step)
        np.testing.assert_allclose((np.array(c.position_m)-a.position_m)*scale, b.velocity_world_m_s, atol=1e-8)
        np.testing.assert_allclose((np.array(c.velocity_world_m_s)-a.velocity_world_m_s)*scale,
                                   b.acceleration_world_m_s2, atol=1e-8)
        r = np.array(b.rotation_world_from_body)
        np.testing.assert_allclose(r.T @ r, np.eye(3), atol=1e-12)
        self.assertAlmostEqual(np.linalg.det(r), 1.)
        local = r.T @ ((np.array(c.rotation_world_from_body)-a.rotation_world_from_body)*scale)
        self.assertAlmostEqual(local[1, 0], b.angular_velocity_body_rad_s[2], places=8)
        self.assertGreater(b.position_m[2], 2.)

    def test_kinematics_are_continuous_at_a_knot(self):
        before, at, after = (self.env.advance_to(t).drone for t in (17*NS-1000, 17*NS, 17*NS+1000))
        self.assertEqual(at.position_m, (13., 3., 2.))
        self.assertEqual(at.velocity_world_m_s, (0., 0., 0.))
        self.assertEqual(at.acceleration_world_m_s2, (0., 0., 0.))
        np.testing.assert_allclose(before.acceleration_world_m_s2, after.acceleration_world_m_s2, atol=1e-6)

    def test_raycast_nearest_range_parallel_and_inside(self):
        frame = self.env.snapshot()
        ray = frame.raycast((5., 5., 2.), (3., 0., 0.), 20.)
        self.assertEqual(ray.obstacle_id, "partition_middle")
        self.assertAlmostEqual(ray.distance_m, 4.8)
        self.assertIsNone(frame.raycast((5., 5., 2.), (0., 0., 1.), 20.))
        self.assertIsNone(frame.raycast((5., 5., 2.), (1., 0., 0.), 4.7))
        self.assertEqual(frame.raycast((10., 5., 2.), (1., 0., 0.), 1.).distance_m, 0.)
        self.assertTrue(frame.occupied((9.8, 5., 2.)))
        self.assertFalse(frame.line_of_sight((10., 5., 2.), (10., 5., 2.)))

    def test_return_corridor_is_blocked_but_detour_remains_open(self):
        current, base = (16., 3., 2.), (2., 3., 2.)
        early = self.env.advance_to(35*NS-1)
        late = self.env.advance_to(35*NS)
        self.assertTrue(early.line_of_sight(current, base))
        self.assertFalse(late.line_of_sight(current, base))
        self.assertEqual(late.raycast(current, (-1., 0., 0.), 14.).obstacle_id, "fallen_pallets")
        points = current, (13., 8., 2.), (7., 8., 2.), base
        self.assertTrue(all(late.line_of_sight(a, b) for a, b in zip(points, points[1:])))

    def test_regions_and_people_use_current_state(self):
        p = (17., 8., 2.)
        self.assertEqual([r.kind for r in self.env.snapshot().regions_at(p)], ["temperature"])
        active = self.env.advance_to(34*NS)
        self.assertEqual({r.kind: r.value for r in active.regions_at(p)},
                         {"fire": .8, "gas": 60, "temperature": 90})
        self.assertEqual(active.regions_at((2., 3., 2.)), ())
        self.assertEqual(active.people[0].state, "distressed")
        self.assertIsNone(self.env.advance_to(42*NS).people[1].position_m)

    def test_validation_rejects_invalid_geometry_timing_and_motion(self):
        for change, error in (
            (lambda c: c["obstacles"][0].update(bounds_m=[[1, 0, 0], [1, 2, 2]]), "positive"),
            (lambda c: c["regions"][0].update(schedule=[[0, .4], [0, .5]]), "ordered"),
            (lambda c: c["people"][0].update(id="west_entrance"), "unique"),
            (lambda c: c["openings"][1].update(bounds_m=[[18, 7.2, 0], [19, 8.8, 6]]), "perimeter"),
            (lambda c: c["motion_limits"].update(speed_m_s=.01), "motion limits"),
            (lambda c: c["obstacles"][-1].update(start_ns=0), "intersects active obstacle"),
            (lambda c: c["trajectory"][1].update(timestamp_ns=0), "strictly increase"),
        ):
            with self.subTest(error=error), TemporaryDirectory() as temp:
                config = json.loads(CONFIG.read_text(encoding="utf-8"))
                change(config)
                path = Path(temp) / "facility.json"
                path.write_text(json.dumps(config), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, error):
                    FacilityEnvironment(path)


if __name__ == "__main__":
    unittest.main()
