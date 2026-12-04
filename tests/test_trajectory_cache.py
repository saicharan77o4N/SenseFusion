import json
import unittest
from dataclasses import replace

from src.navigation.adaptive_navigation import NavigationDecision, NavigationMode, NavigationState
from src.navigation.imu_motion import MotionStatus
from src.navigation.lidar_odometry import OdometryStatus
from src.navigation.trajectory_cache import TrajectoryCache, TrajectoryCachePipeline
from tests import test_adaptive_navigation as adaptive_tests
from tests import test_gps_lidar_alignment as alignment_tests
import numpy as np


def decision(t, position=(0.,0.,0.), *, frame='lidar_segment_0', origin='lidar_origin', segment=0,
             continuity=True, kind='measurement_derived', uncertainty=.2, stamp=None, reasons=(), sources=('lidar',)):
    state=NavigationState(t,position,frame if position is not None else None,
        (t if stamp is None else stamp) if position is not None else None,None,None,None,None,segment if position is not None else None,
        uncertainty if position is not None else None,None,continuity,kind,'unknown',origin if position is not None else None)
    return NavigationDecision(state,NavigationMode.LIDAR_ONLY,sources,(),None,False,reasons,('test_provenance',))


class TrajectoryCacheTests(unittest.TestCase):
    def setUp(self):
        self.cache=TrajectoryCache(overrides={'min_distance_m':1.,'max_interval_ns':1_000_000_000,'max_waypoints':20})

    def test_distance_time_and_provenance(self):
        first=self.cache.observe(decision(1,continuity=False))
        self.assertTrue(first.mission_start); self.assertTrue(first.segment_start); self.assertTrue(first.path_start)
        self.assertIsNone(self.cache.observe(decision(100,(.5,0,0))))
        moved=self.cache.observe(decision(200,(1.,0,0),kind='corrected',sources=('lidar','gps')))
        self.assertEqual(moved.previous_waypoint_id,first.waypoint_id); self.assertEqual(moved.position_kind,'corrected')
        timed=self.cache.observe(decision(1_000_000_200,(1.,0,0),kind='predicted',sources=('imu',)))
        self.assertEqual(timed.previous_waypoint_id,moved.waypoint_id)
        self.assertFalse(timed.verified_return_evidence); self.assertEqual(timed.position_kind,'predicted')
        self.assertEqual(timed.active_sources,('imu',)); self.assertEqual(timed.position_origin,'lidar_origin')
        self.assertEqual(json.loads(self.cache.to_json())['waypoints'][-1]['decision_provenance'],['test_provenance'])

    def test_gps_failure_and_lidar_failure_keep_only_compatible_links(self):
        harness=adaptive_tests.AdaptiveTests(); harness.setUp()
        first=self.cache.observe(harness.engine.process(harness.item(1_000_000_000,gps=True)))
        harness.lidar.status=OdometryStatus.ACCEPTED
        # GPS failure with uninterrupted LiDAR is not an artificial break.
        lidar=self.cache.observe(harness.engine.process(harness.item(2_000_000_000,gps=False)))
        self.assertEqual(lidar.previous_waypoint_id,first.waypoint_id)
        # LiDAR loss and initialized IMU prediction stay in the same segment.
        harness.lidar.status=OdometryStatus.REJECTED; harness.imu.status=MotionStatus.TRANSLATION
        predicted=self.cache.observe(harness.engine.process(harness.item(3_000_000_000,lidar=False)))
        self.assertEqual(predicted.previous_waypoint_id,lidar.waypoint_id)
        self.assertEqual(predicted.position_kind,'predicted'); self.assertFalse(predicted.verified_return_evidence)
        harness.imu.status=MotionStatus.UNAVAILABLE
        gps=self.cache.observe(harness.engine.process(harness.item(4_000_000_000,gps=True,lidar=False,imu=False)))
        self.assertIsNone(gps.previous_waypoint_id); self.assertEqual(gps.coordinate_frame,'gps_world')
        self.assertNotEqual(gps.position_origin,predicted.position_origin)

    def test_unknown_uncertainty_rejection_and_total_loss_break_links_even_if_skipped(self):
        first=self.cache.observe(decision(1,continuity=False))
        self.assertIsNone(self.cache.observe(decision(2,(.1,0,0))))
        self.assertIsNone(self.cache.observe(decision(3,position=None,reasons=('position_uncertainty_limit',))))
        after=self.cache.observe(decision(4,(.2,0,0)))
        self.assertIsNone(after.previous_waypoint_id); self.assertEqual(after.break_reason,'position_unavailable_or_invalid')
        self.assertFalse(after.segment_start); self.assertNotEqual(first.waypoint_id,after.waypoint_id)
        self.cache.observe(decision(5,position=None,reasons=('all_unavailable',)))
        restored=self.cache.observe(decision(6,(.3,0,0)))
        self.assertIsNone(restored.previous_waypoint_id); self.assertTrue(restored.path_start)

    def test_segment_reset_and_gps_correction_invalidation(self):
        first=self.cache.observe(decision(1,continuity=False))
        second=self.cache.observe(decision(2,(1.,0,0),kind='corrected'))
        self.assertEqual(second.previous_waypoint_id,first.waypoint_id)
        reset=self.cache.observe(decision(3,(.96,0,0),continuity=False,
            reasons=('gps_correction_discarded_alignment_invalidated',)))
        self.assertFalse(reset.segment_start); self.assertTrue(reset.path_start)
        self.assertIsNone(reset.previous_waypoint_id); self.assertIn('gps_correction_discarded_alignment_invalidated',reset.reasons)
        new=self.cache.observe(decision(4,(0,0,0),frame='lidar_segment_1',segment=1,continuity=False))
        self.assertTrue(new.segment_start); self.assertTrue(new.path_start); self.assertIsNone(new.previous_waypoint_id)

    def test_real_correction_invalidation_breaks_cached_chain(self):
        harness=alignment_tests.CorrectionIntegrationTests(); harness.setUp()
        for i,p in enumerate(alignment_tests.POINTS[:6],1):
            p=np.asarray(p,dtype=float)
            reading=alignment_tests.gps(i,alignment_tests.R@p+alignment_tests.T,stamp=i*100_000_000)
            self.cache.observe(harness.step(i,p,reading,continuous=i>1))
        p=np.asarray(alignment_tests.POINTS[6],dtype=float)
        gps_position=alignment_tests.R@(p+np.array((.3,0,0)))+alignment_tests.T
        self.cache.observe(harness.step(7,p,alignment_tests.gps(7,gps_position,stamp=700_000_000)))
        self.cache.observe(harness.step(8,p))
        changed=alignment_tests.gps(9,alignment_tests.R@p+alignment_tests.T,stamp=900_000_000)
        changed.coordinate_frame='different_gps_frame'
        result=harness.step(9,p,changed); waypoint=self.cache.observe(result)
        self.assertFalse(result.state.continuity)
        self.assertIsNone(waypoint.previous_waypoint_id)
        self.assertIn('gps_correction_discarded_alignment_invalidated',waypoint.reasons)

    def test_real_uncertainty_gate_breaks_chain_before_recovery(self):
        harness=adaptive_tests.AdaptiveTests(); harness.setUp()
        self.cache.observe(harness.engine.process(harness.item(1_000_000_000)))
        harness.lidar.status=OdometryStatus.ACCEPTED
        harness.engine.config['max_position_uncertainty_m']=.001
        rejected=harness.engine.process(harness.item(2_000_000_000))
        self.assertIn('position_uncertainty_limit',rejected.reasons)
        self.assertIsNone(self.cache.observe(rejected))
        harness.engine.config['max_position_uncertainty_m']=5.
        restored=self.cache.observe(harness.engine.process(harness.item(3_000_000_000)))
        self.assertIsNone(restored.previous_waypoint_id)

    def test_gps_retained_reading_is_not_a_new_waypoint(self):
        gps=decision(1,frame='gps_world',origin='gps_origin',segment=None,continuity=False,kind='measurement')
        self.cache.observe(gps)
        held=replace(gps,state=replace(gps.state,timestamp_ns=2,position_timestamp_ns=1,position_kind='retained_measurement'))
        self.assertIsNone(self.cache.observe(held)); self.assertEqual(len(self.cache.waypoints()),1)
        fresh=replace(gps,state=replace(gps.state,timestamp_ns=3,position_timestamp_ns=3))
        result=self.cache.observe(fresh); self.assertIsNone(result.previous_waypoint_id)

    def test_initial_position_loss_does_not_fabricate_mission_start_anchor(self):
        self.assertIsNone(self.cache.observe(decision(1,position=None)))
        point=self.cache.observe(decision(2,continuity=False))
        self.assertTrue(point.first_valid_position); self.assertFalse(point.mission_start)
        snapshot=self.cache.to_dict()
        self.assertEqual(snapshot['first_decision_timestamp_ns'],1)
        self.assertFalse(snapshot['mission_start_position_observed'])

    def test_incompatible_origin_invalid_data_and_order(self):
        self.cache.observe(decision(1,continuity=False))
        origin=self.cache.observe(decision(2,(1,0,0),origin='different_origin'))
        self.assertIsNone(origin.previous_waypoint_id)
        self.assertIsNone(self.cache.observe(decision(3,(float('nan'),0,0))))
        after=self.cache.observe(decision(4,(2,0,0),origin='different_origin'))
        self.assertIsNone(after.previous_waypoint_id)
        with self.assertRaises(ValueError): self.cache.observe(decision(4))

    def test_memory_limit_pins_mission_anchor_and_cuts_evicted_links(self):
        cache=TrajectoryCache(overrides={'max_waypoints':3})
        for i in range(8): cache.observe(decision(i+1,(float(i),0,0),continuity=i!=0))
        points=cache.waypoints(); self.assertEqual(len(points),3); self.assertTrue(points[0].mission_start)
        self.assertEqual(points[0].waypoint_id,0); self.assertIsNone(points[1].previous_waypoint_id)
        self.assertTrue(points[1].history_truncated); self.assertEqual(points[2].previous_waypoint_id,points[1].waypoint_id)
        self.assertEqual(cache.to_dict()['evicted_waypoints'],5)
        # Segment anchors are bounded too, and their eviction is counted.
        cache.observe(decision(9,frame='lidar_segment_1',segment=1,continuity=False))
        cache.observe(decision(10,frame='lidar_segment_2',segment=2,continuity=False))
        cache.observe(decision(11,frame='lidar_segment_3',segment=3,continuity=False))
        self.assertGreater(cache.to_dict()['evicted_segment_anchors'],0)

    def test_invalid_configuration(self):
        for overrides in ({'max_waypoints':1},{'min_distance_m':float('nan')},{'max_interval_ns':0}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError): TrajectoryCache(overrides=overrides)

    def test_scan_time_decisions_are_bounded_and_cleared_at_breaks(self):
        cache=TrajectoryCache(overrides={'max_waypoints':2})
        for timestamp in (1,2,3):
            cache.observe(decision(timestamp,continuity=timestamp>1))
        self.assertEqual([d.state.timestamp_ns for d in cache.recent_decisions()],[2,3])
        reset=decision(4,continuity=False,reasons=('gps_correction_discarded_alignment_invalidated',))
        cache.observe(reset)
        self.assertEqual(cache.recent_decisions(),(reset,))
        cache.observe(decision(5,position=None))
        self.assertEqual(cache.recent_decisions(),())

    def test_wrapper_returns_original_decisions_and_closes(self):
        class Pipeline:
            def __init__(self): self.values=[decision(1,continuity=False),None]; self.closed=False
            def read(self): return self.values.pop(0)
            def close(self): self.closed=True
        source=Pipeline(); original=source.values[0]
        with TrajectoryCachePipeline(source,self.cache) as wrapper:
            self.assertIs(wrapper.read(),original); self.assertIsNone(wrapper.read())
        self.assertTrue(source.closed); self.assertEqual(len(self.cache.waypoints()),1)


if __name__=='__main__': unittest.main()
