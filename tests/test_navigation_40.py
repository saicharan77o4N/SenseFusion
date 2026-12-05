import unittest

import numpy as np

from src.navigation.lidar_odometry import LidarOdometry, point_to_plane_diagnostics
from src.runtime import create_simulated_runtime
from src.simulation.navigation import DENSE_ODOMETRY, SimulatedNavigation


class NavigationAccuracyTests(unittest.TestCase):
    def test_point_plane_diagnostics_follow_target_normal_and_transform_direction(self):
        points = np.array([[x, y, 0.] for x in range(4) for y in range(4)])
        normals = np.tile([0., 0., 1.], (len(points), 1))
        moved = points + [20., 0., .25]
        matches = np.column_stack([np.arange(len(points))] * 2)
        transform = np.eye(4)
        transform[:3, 3] = [-20., 0., 0.]
        residual, ratio = point_to_plane_diagnostics(moved, points, normals, matches, transform)
        self.assertAlmostEqual(residual, .25)
        self.assertAlmostEqual(ratio, 0.)
        transform[2, 3] = -.25
        self.assertAlmostEqual(point_to_plane_diagnostics(moved, points, normals, matches, transform)[0], 0.)

    def test_well_conditioned_intersections_observe_all_six_dimensions(self):
        rng = np.random.default_rng(42)
        points = rng.normal(size=(60, 3))
        normals = np.repeat(np.eye(3), 20, axis=0)
        matches = np.column_stack([np.arange(len(points))] * 2)
        residual, ratio = point_to_plane_diagnostics(points, points, normals, matches, np.eye(4))
        self.assertEqual(residual, 0.)
        self.assertGreater(ratio, DENSE_ODOMETRY['min_point_to_plane_geometry_ratio'])

    def test_candidate_is_explicit_and_recorded_icp_defaults_are_unchanged(self):
        self.assertEqual(LidarOdometry().config['method'], 'point_to_point')
        self.assertEqual(SimulatedNavigation().engine.odometry.config['method'], 'point_to_point')
        with self.assertRaises(ValueError):
            create_simulated_runtime(navigation_profile='unknown')
