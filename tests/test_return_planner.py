import json
import unittest
from dataclasses import replace
from types import SimpleNamespace as N

from src.navigation.return_planner import ReturnPlanner, ReturnRouteRequests, ReturnStatus
from src.navigation.trajectory_cache import TrajectoryCache
from src.sensor_health import HealthState
from tests.test_trajectory_cache import decision


def health(now,availability,*,freshness=HealthState.HEALTHY,validity=HealthState.HEALTHY):
    return N(timestamp_ns=now,sensors=(N(modality='gps',decision_timestamp_ns=now,availability=availability,freshness=freshness,validity=validity),))


class ReturnPlannerTests(unittest.TestCase):
    def setUp(self):
        self.cache=TrajectoryCache(overrides={'min_distance_m':1.,'max_interval_ns':1_000_000_000,'max_waypoints':20})
        self.planner=ReturnPlanner(self.cache,mission_start_confirmed=True)

    def add(self,d): self.cache.observe(d); return d

    def test_complete_reverse_route_with_unsampled_current(self):
        self.add(decision(1,(0,0,0),continuity=False))
        self.add(decision(2,(1,0,0),kind='corrected'))
        current=self.add(decision(3,(1.5,0,0)))
        route=self.planner.plan(current)
        self.assertEqual(route.status,ReturnStatus.COMPLETE)
        self.assertEqual([p.position_m for p in route.waypoints],[(1.5,0,0),(1,0,0),(0,0,0)])
        self.assertEqual(route.waypoints[1].position_kind,'corrected')
        self.assertAlmostEqual(route.distance_m,1.5); self.assertAlmostEqual(route.max_position_uncertainty_m,.2)
        self.assertEqual(json.loads(route.to_json())['status'],'complete_candidate')
        self.assertIn('obstacle_and_hazard_validation_required',route.provenance)

    def test_independent_segment_offers_partial_not_complete(self):
        self.add(decision(1,continuity=False))
        self.add(decision(2,position=None))
        self.add(decision(3,(0,0,0),frame='lidar_segment_1',segment=1,continuity=False))
        current=self.add(decision(4,(2,0,0),frame='lidar_segment_1',segment=1))
        route=self.planner.plan(current)
        self.assertEqual(route.status,ReturnStatus.PARTIAL); self.assertEqual(route.distance_m,2.)
        self.assertIn('mission_start_not_reachable_in_current_segment',route.reasons)
        self.assertTrue(all(p.coordinate_frame=='lidar_segment_1' for p in route.waypoints))

    def test_gap_and_explicit_continuity_break_reject(self):
        self.add(decision(1,continuity=False)); self.add(decision(2,(1,0,0)))
        self.add(decision(3,position=None))
        self.add(decision(4,(2,0,0),continuity=False))
        current=self.add(decision(5,(3,0,0)))
        result=self.planner.plan(current)
        self.assertEqual(result.status,ReturnStatus.REJECTED)
        self.assertIn('no_reachable_mission_or_segment_anchor',result.reasons)

    def test_unknown_position_stale_decision_and_retained_gps_rejected(self):
        self.add(decision(1,continuity=False)); missing=self.add(decision(2,position=None))
        self.assertEqual(self.planner.plan(missing).reasons,('current_position_unavailable',))
        self.assertEqual(self.planner.plan(decision(1,continuity=False)).reasons,('current_decision_not_attached_to_live_cache',))
        gps=self.add(decision(3,frame='gps',origin='gps_origin',segment=None,continuity=False,kind='retained_measurement',stamp=2))
        self.assertEqual(self.planner.plan(gps).reasons,('current_position_not_current',))

    def test_delayed_historical_position_is_not_treated_as_a_current_path_point(self):
        self.add(decision(2,continuity=False,stamp=1))
        current=self.add(decision(3,(1,0,0)))
        self.assertEqual(self.planner.plan(current).reasons,('waypoint_position_not_current',))

    def test_stale_or_retained_intermediate_fix_rejects_sampled_and_live_links(self):
        for kind,stamp in (('measurement_derived',1),('retained_measurement',2)):
            for displacement in (.1,1.):
                with self.subTest(kind=kind,displacement=displacement):
                    cache=TrajectoryCache()
                    planner=ReturnPlanner(cache,mission_start_confirmed=True)
                    cache.observe(decision(1,continuity=False))
                    middle=cache.observe(decision(2,(displacement,0,0),kind=kind,stamp=stamp))
                    self.assertEqual(middle is None,displacement<1.)
                    live=decision(3,(displacement+.1,0,0))
                    self.assertIsNone(cache.observe(live))
                    self.assertEqual(planner.plan(live).status,ReturnStatus.REJECTED)
                    stored=decision(4,(2.5,0,0))
                    self.assertIsNotNone(cache.observe(stored))
                    self.assertEqual(planner.plan(stored).status,ReturnStatus.REJECTED)

    def test_deduplicated_retained_fix_still_marks_the_connection(self):
        self.add(decision(1,kind='measurement',continuity=False))
        held=decision(2,kind='retained_measurement',stamp=1)
        self.assertIsNone(self.cache.observe(held))
        current=self.add(decision(3,(1.5,0,0)))
        self.assertEqual(self.planner.plan(current).reasons,('noncurrent_position_in_cached_connection',))

    def test_predicted_waypoints_and_skipped_predictions_rejected(self):
        self.add(decision(1,continuity=False)); self.add(decision(2,(1,0,0),kind='predicted',sources=('imu',)))
        current=self.add(decision(3,(2,0,0)))
        self.assertEqual(self.planner.plan(current).reasons,('unverified_predicted_waypoint',))
        self.setUp(); self.add(decision(1,continuity=False))
        self.add(decision(2,(.1,0,0),kind='predicted',sources=('imu',)))
        current=self.add(decision(3,(1,0,0)))
        self.assertEqual(self.planner.plan(current).reasons,('unverified_prediction_in_cached_connection',))
        self.setUp(); self.add(decision(1,continuity=False))
        current=self.add(decision(2,(.1,0,0),kind='predicted',sources=('imu',)))
        self.assertEqual(self.planner.plan(current).reasons,('unverified_current_prediction',))

    def test_hidden_high_or_unknown_uncertainty_blocks_connections(self):
        for uncertainty,reason in ((4.,'cached_connection_uncertainty_unacceptable'),(None,'unknown_uncertainty_in_cached_connection')):
            with self.subTest(uncertainty=uncertainty):
                self.setUp(); self.add(decision(1,continuity=False))
                self.add(decision(2,(.1,0,0),uncertainty=uncertainty))
                current=self.add(decision(3,(1,0,0)))
                self.assertEqual(self.planner.plan(current).reasons,(reason,))
        self.setUp(); self.add(decision(1,continuity=False))
        self.add(decision(2,(.1,0,0),uncertainty=3.))
        current=self.add(decision(3,(.2,0,0)))
        self.assertEqual(self.planner.plan(current).reasons,('current_connection_uncertainty_unacceptable',))

    def test_eviction_and_incompatible_origin_reject(self):
        cache=TrajectoryCache(overrides={'max_waypoints':3}); planner=ReturnPlanner(cache)
        for i in range(5): current=decision(i+1,(i,0,0),continuity=i>0); cache.observe(current)
        self.assertEqual(planner.plan(current).reasons,('predecessor_evicted',))
        self.setUp(); self.add(decision(1,continuity=False))
        current=self.add(decision(2,(1,0,0),origin='another_origin'))
        self.assertNotEqual(self.planner.plan(current).status,ReturnStatus.COMPLETE)

    def test_missing_base_anchor_never_claims_complete(self):
        self.add(decision(1,position=None)); current=self.add(decision(2,continuity=False))
        result=self.planner.plan(current)
        self.assertEqual(result.status,ReturnStatus.PARTIAL)
        self.assertIn('mission_start_not_reachable_in_current_segment',result.reasons)

    def test_attaching_cache_late_does_not_assume_actual_mission_start(self):
        self.add(decision(1,continuity=False)); current=self.add(decision(2,(1,0,0)))
        result=ReturnPlanner(self.cache).plan(current)
        self.assertEqual(result.status,ReturnStatus.PARTIAL)
        self.assertEqual(result.reasons,('mission_start_not_confirmed',))

    def test_requests_manual_and_edge_triggered_explicit_gps_failure(self):
        controller=ReturnRouteRequests(self.planner)
        self.assertIsNone(controller.process(decision(1,continuity=False),health(1,HealthState.HEALTHY)))
        loss=controller.process(decision(2,(1,0,0)),health(2,HealthState.UNAVAILABLE))
        self.assertEqual(loss.trigger,'gps_failure'); self.assertEqual(loss.status,ReturnStatus.COMPLETE)
        self.assertIsNone(controller.process(decision(3,(1.1,0,0)),health(3,HealthState.UNAVAILABLE)))
        manual=controller.process(decision(4,(1.2,0,0)),health(4,HealthState.UNAVAILABLE),manual=True)
        self.assertEqual(manual.trigger,'manual'); self.assertEqual(manual.status,ReturnStatus.COMPLETE)
        self.assertIsNone(controller.process(decision(5,(1.3,0,0)),health(5,HealthState.HEALTHY)))
        failed=controller.process(decision(6,position=None),health(6,HealthState.UNAVAILABLE))
        self.assertEqual(failed.trigger,'gps_failure'); self.assertEqual(failed.status,ReturnStatus.REJECTED)

    def test_uncertain_or_missing_health_does_not_trigger(self):
        controller=ReturnRouteRequests(self.planner)
        self.assertIsNone(controller.process(decision(1,continuity=False)))
        self.assertIsNone(controller.process(decision(2),health(1,HealthState.UNAVAILABLE)))
        self.assertIsNone(controller.process(decision(3),health(3,HealthState.UNKNOWN)))

    def test_stale_or_invalid_gps_triggers_only_once_until_healthy(self):
        controller=ReturnRouteRequests(self.planner)
        controller.process(decision(1,continuity=False),health(1,HealthState.HEALTHY))
        stale=controller.process(decision(2,(1,0,0)),health(2,HealthState.HEALTHY,freshness=HealthState.STALE))
        self.assertEqual(stale.trigger,'gps_failure')
        self.assertIsNone(controller.process(decision(3,(2,0,0)),health(3,HealthState.HEALTHY,validity=HealthState.INVALID)))
        controller.process(decision(4,(3,0,0)),health(4,HealthState.HEALTHY))
        invalid=controller.process(decision(5,(4,0,0)),health(5,HealthState.HEALTHY,validity=HealthState.INVALID))
        self.assertEqual(invalid.trigger,'gps_failure')


if __name__=='__main__': unittest.main()
