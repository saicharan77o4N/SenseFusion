"""Controlled geometry and admission checks through the actual route validator."""
import json
from dataclasses import replace
from types import SimpleNamespace as N
import unittest

import numpy as np

from src.navigation.route_validator import LidarEvidence, LocalizedSensorPose, RouteValidator, SegmentStatus
from src.navigation.return_planner import ReturnPoint, ReturnRoute, ReturnStatus
from src.navigation.spatial_coverage import RaySpaceConfig, RaySpaceEstimator
from src.sensor_health import Eligibility, HealthState

NS = 1_000_000_000


def fixture(points, *, now=NS, origin=(0., 0., 0.), rotation=None, uncertainty=0.):
    rot = np.eye(3) if rotation is None else np.asarray(rotation, dtype=float)
    state = N(timestamp_ns=now, position_timestamp_ns=now, orientation_timestamp_ns=now,
              position_frame='local_0', orientation_frame='local_0', position_origin='lidar_origin',
              segment=0, position_kind='measurement_derived', orientation_kind='measurement_derived',
              position_m=origin, orientation=rot, position_uncertainty_m=uncertainty,
              orientation_uncertainty_rad=0.)
    decision = N(state=state, active_sources=('lidar',))
    xyz = np.asarray(points, dtype=float).reshape(-1, 3)
    scan = N(timestamp_ns=now, coordinate_frame='os1_lidar', sensor_id='lidar', xyz=xyz, point_count=len(xyz))
    sensor = N(sensor_id='lidar', modality='lidar', decision_timestamp_ns=now,
               measurement_timestamp_ns=now, reliability=N(eligibility=Eligibility.ELIGIBLE, effective_score=1.),
               **{k: HealthState.HEALTHY for k in ('availability', 'freshness', 'validity', 'signal_quality', 'temporal_stability')})
    transform = np.eye(4)
    transform[:3, :3] = rot
    transform[:3, 3] = origin
    pose = LocalizedSensorPose(now, 'local_0', 0, 'lidar_origin', transform, uncertainty, 0., True, 'test fixture')
    return LidarEvidence('scan:1', scan, N(timestamp_ns=now, sensors=(sensor,)), pose), decision


class RaySpaceTests(unittest.TestCase):
    def setUp(self):
        self.estimator = RaySpaceEstimator()

    def test_sparse_ray_not_clearance(self):
        evidence, decision = fixture([(4., 0., 0.)])
        r = self.estimator.estimate(evidence, decision)
        self.assertTrue(r.available)
        self.assertIn((8, 0, 0), r.hit_cells)
        self.assertIn((2, 0, 0), r.ray_supported_cells)
        self.assertNotIn((9, 0, 0), r.ray_supported_cells)
        self.assertNotIn((0, 2, 0), r.ray_supported_cells)
        self.assertFalse(set(r.hit_cells) & set(r.ray_supported_cells))
        payload = json.loads(r.to_json())
        self.assertEqual(payload['confirmed_obstacle_coverage'], [])
        self.assertEqual(payload['confirmed_hazard_coverage'], [])

    def test_exact_live_context_and_no_serialized_objects(self):
        e, d = fixture([(4., 0., 0.)])
        r = self.estimator.estimate(e, d)
        self.assertTrue(r.matches(d, e))
        self.assertFalse(r.matches(N(**vars(d)), e))
        self.assertFalse(r.matches(d, replace(e)))
        self.assertNotIn('_decision', r.to_dict())
        self.assertNotIn('_evidence', r.to_dict())

    def test_route_stays_unknown_without_independent_coverage(self):
        e, d = fixture([(4., 0., 0.)])
        r = self.estimator.estimate(e, d)
        self.assertTrue(r.ray_supported_cells)
        a = ReturnPoint((0., 0., 0.), 'local_0', 'lidar_origin', 0, NS,
                        'measurement_derived', 0., ('lidar',), None)
        b = replace(a, position_m=(1., 0., 0.))
        route = ReturnRoute(ReturnStatus.COMPLETE, 'manual', NS, (a, b), 1., 0., (), (), (d,))
        v = RouteValidator().validate(route, d, NS, lidar_observations=(e,))
        self.assertEqual(v.status, SegmentStatus.UNKNOWN)
        self.assertEqual(v.evidence_coverage, 0.)

    def test_nearer_hit_shadows_sampled_far_ray(self):
        e, d = fixture([(1., 0., 0.), (4., 0., 0.)])
        r = self.estimator.estimate(e, d)
        self.assertEqual(set(r.hit_cells), {(2, 0, 0), (8, 0, 0)})
        self.assertFalse(any(k[0] >= 2 for k in r.ray_supported_cells))

    def test_all_hits_retained_under_ray_budget(self):
        e, d = fixture([(4., 0., 0.), (0., 4., 0.), (0., 0., 4.)])
        estimator = RaySpaceEstimator(RaySpaceConfig(max_rays=1))
        r = estimator.estimate(e, d)
        self.assertEqual(r.sampled_rays, 1)
        self.assertEqual(set(r.hit_cells), {(8, 0, 0), (0, 8, 0), (0, 0, 8)})
        self.assertEqual(r.to_json(), estimator.estimate(e, d).to_json())

    def test_published_rotation_translation(self):
        e, d = fixture([(4., 0., 0.)], origin=(10., 20., 3.),
                       rotation=((0., -1., 0.), (1., 0., 0.), (0., 0., 1.)))
        r = self.estimator.estimate(e, d)
        self.assertEqual(r.grid_origin_m, (10., 20., 3.))
        self.assertEqual(r.hit_cells, ((0, 8, 0),))
        self.assertEqual(r.cell_center((0, 8, 0)), (10., 24., 3.))

    def test_uncertainty_shortens_support(self):
        low = self.estimator.estimate(*fixture([(4., 0., 0.)]))
        high = self.estimator.estimate(*fixture([(4., 0., 0.)], uncertainty=2.))
        self.assertTrue(set(high.ray_supported_cells) < set(low.ray_supported_cells))
        self.assertEqual(high.hit_cells, low.hit_cells)

    def test_unhealthy_scan_rejected(self):
        e, d = fixture([(4., 0., 0.)])
        e.health.sensors[0].signal_quality = HealthState.DEGRADED
        r = self.estimator.estimate(e, d)
        self.assertFalse(r.available)
        self.assertIn('lidar_health_ineligible', r.reasons)
        self.assertEqual(r.hit_cells, ())

    def test_wrong_pose_rejected(self):
        e, d = fixture([(4., 0., 0.)])
        transform = e.pose.local_from_origin.copy()
        transform[0, 3] = 1.
        r = self.estimator.estimate(replace(e, pose=replace(e.pose, local_from_origin=transform)), d)
        self.assertFalse(r.available)
        self.assertIn('lidar_pose_disagrees_with_navigation', r.reasons)

    def test_stale_and_future_scans_rejected(self):
        e, d = fixture([(4., 0., 0.)])
        for now in (NS-1, NS+1):
            d.state.timestamp_ns = now
            r = self.estimator.estimate(e, d)
            self.assertFalse(r.available)
            self.assertIn('scan_not_current', r.reasons)

    def test_unverified_navigation_rejected(self):
        e, d = fixture([(4., 0., 0.)])
        d.state.position_kind = 'predicted'
        r = self.estimator.estimate(e, d)
        self.assertFalse(r.available)
        self.assertIn('current_lidar_pose_unavailable', r.reasons)

    def test_zero_and_nonfinite_returns_rejected(self):
        for point in ((0., 0., 0.), (float('nan'), 0., 0.)):
            r = self.estimator.estimate(*fixture([point]))
            self.assertFalse(r.available)
            self.assertEqual(r.ray_supported_cells, ())

    def test_range_cap_and_no_invented_hit(self):
        estimator = RaySpaceEstimator(RaySpaceConfig(max_range_m=2.))
        r = estimator.estimate(*fixture([(20., 0., 0.)]))
        self.assertTrue(r.available)
        self.assertEqual(r.hit_cells, ())
        self.assertTrue(r.ray_supported_cells)
        self.assertTrue(all(abs(k[0]) <= 4 for k in r.ray_supported_cells))

    def test_empty_support_preserves_hit(self):
        r = self.estimator.estimate(*fixture([(0.5, 0., 0.)]))
        self.assertTrue(r.available)
        self.assertEqual(r.hit_cells, ((1, 0, 0),))
        self.assertEqual(r.ray_supported_cells, ())

    def test_invalid_config(self):
        for kwargs in ({'voxel_size_m': 0}, {'max_rays': True}, {'max_range_m': float('inf')},
                       {'voxel_size_m': .01}, {'max_rays': 8192, 'max_range_m': 50.}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                RaySpaceConfig(**kwargs)


if __name__ == '__main__':
    unittest.main()
