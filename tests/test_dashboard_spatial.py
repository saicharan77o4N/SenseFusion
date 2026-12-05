from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase

import numpy as np

from dashboard.spatial import project_spatial_report
from src.navigation.adaptive_navigation import NavigationState
from src.runtime.navigation_source import _display_scan
from src.sensor_health import Eligibility


class DashboardSpatialTests(TestCase):
    def test_display_samples_use_current_pose_and_bounded_sensor_local_fallback(self):
        now = 42
        points = np.array([[1., 0., 0.], [2., 0., 0.], [3., 0., 0.], [4., 0., 0.]])
        scan = SimpleNamespace(timestamp_ns=now, sensor_id='lidar', scan_id='scan', coordinate_frame='os1_lidar', xyz=points)
        rel = SimpleNamespace(eligibility=Eligibility.ELIGIBLE, effective_score=1.)
        health = SimpleNamespace(timestamp_ns=now, sensors=[SimpleNamespace(modality='lidar', sensor_id='lidar',
            decision_timestamp_ns=now, measurement_timestamp_ns=now, reliability=rel)])
        item = SimpleNamespace(observation=SimpleNamespace(lidar=scan), health=health)
        state = NavigationState(now, (5., 3., 1.), 'lidar_segment_0', now,
            ((0., -1., 0.), (1., 0., 0.), (0., 0., 1.)), 'lidar_segment_0', now, None,
            0, .2, .03, True, 'measurement_derived', 'measurement_derived', 'lidar_origin')
        decision = SimpleNamespace(state=state, active_sources=('lidar',))
        current = _display_scan(item, decision, 2)
        self.assertEqual(current['points'], [[5., 4., 1.], [5., 6., 1.]])
        local = _display_scan(item, SimpleNamespace(state=replace(state, orientation=None), active_sources=('lidar',)), 2)
        self.assertTrue(local['sensor_local'])
        self.assertEqual(local['points'], [[1., 0., 0.], [3., 0., 0.]])
        health.timestamp_ns -= 1
        self.assertIsNone(_display_scan(item, decision, 2))

    def test_foreign_reference_cannot_carry_clearance_or_world_geometry(self):
        mission = dict(mission_id='mission', clock_id='active', synthetic=True)
        ref = dict(mission={**mission, 'clock_id': 'old'}, coordinate_frame='lidar_segment_0',
                   position_origin='lidar_origin', segment=0)
        point = {**ref, 'position_m': (0., 0., 0.), 'position_timestamp_ns': 4}
        data = dict(navigation={}, spatial_reference=ref, trajectory={'waypoints': []},
            original_route=dict(decision_timestamp_ns=4, status='complete_candidate', waypoints=[point],
                                distance_m=1., reasons=[]),
            original_impact=dict(status='provisionally_clear', accepted_zones=[]),
            alternative=None, alternative_impact=None)
        projection = project_spatial_report(data, 4, mission)
        self.assertIsNone(projection['reference'])
        self.assertEqual(projection['routes'][0]['status'], 'unknown')
        self.assertEqual(projection['routes'][0]['points'], [])
