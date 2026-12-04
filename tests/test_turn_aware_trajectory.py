"""Controlled regression tests for retaining measured corners causally."""
from dataclasses import replace
from types import SimpleNamespace as N
import math
import unittest

from src.navigation.trajectory_cache import TrajectoryCache
from src.navigation.return_planner import ReturnPlanner, ReturnStatus

MS=1_000_000

def decision(ms,point,*,unc=.1,kind='measurement_derived',stamp=None,segment=0,continuous=True,frame='local_0'):
    now=ms*MS
    s=N(timestamp_ns=now,position_m=point,position_timestamp_ns=now if stamp is None else stamp*MS,
        position_uncertainty_m=unc,position_frame=frame,position_origin='lidar_origin',segment=segment,
        position_kind=kind,continuity=continuous)
    return N(state=s,active_sources=('lidar',),provenance=('fixture',),reasons=())

class TurnAwareTests(unittest.TestCase):
    def make(self,**overrides):
        return TrajectoryCache(overrides=overrides)

    def feed(self,cache,*decisions):
        for d in decisions: cache.observe(d)
        return cache.waypoints()

    def test_retain_corner_before_current_due(self):
        c=self.make(); a=decision(0,(0,0,0)); b=decision(200,(.6,0,0)); d=decision(400,(.6,.9,0))
        self.assertIsNotNone(c.observe(a)); self.assertIsNone(c.observe(b))
        promoted=c.observe(d)
        self.assertEqual(promoted.position_m,b.state.position_m)
        self.assertEqual(promoted.decision_timestamp_ns,b.state.timestamp_ns)
        self.assertEqual(promoted.position_timestamp_ns,b.state.timestamp_ns)
        r=ReturnPlanner(c,mission_start_confirmed=True).plan(d)
        self.assertEqual(r.status,ReturnStatus.COMPLETE)
        self.assertEqual([p.position_m for p in r.waypoints],[d.state.position_m,b.state.position_m,a.state.position_m])
        self.assertAlmostEqual(r.distance_m,1.5)

    def test_both_corner_and_due_current(self):
        c=self.make(); a=decision(0,(0,0,0)); b=decision(200,(.6,0,0)); d=decision(400,(.6,1.1,0))
        w=self.feed(c,a,b,d)
        self.assertEqual([x.decision_timestamp_ns for x in w],[0,200*MS,400*MS])
        self.assertEqual([x.previous_waypoint_id for x in w],[None,0,1])

    def test_straight_line_original_sampling(self):
        c=self.make(); w=self.feed(c,decision(0,(0,0,0)),decision(200,(.4,0,0)),decision(400,(.8,0,0)),decision(600,(1.2,0,0)))
        self.assertEqual(len(w),2)

    def test_interval_original_sampling(self):
        c=self.make(); w=self.feed(c,decision(0,(0,0,0)),decision(500,(.1,0,0)),decision(1000,(.2,0,0)))
        self.assertEqual([x.decision_timestamp_ns for x in w],[0,1000*MS])

    def test_tiny_outgoing_motion_not_a_turn(self):
        c=self.make(); w=self.feed(c,decision(0,(0,0,0)),decision(200,(.5,0,0)),decision(400,(.5,.02,0)))
        self.assertEqual(len(w),1)

    def test_reversal_and_vertical_turn(self):
        for p in [(0,0,0),(.5,0,.5)]:
            with self.subTest(point=p):
                c=self.make(); w=self.feed(c,decision(0,(0,0,0)),decision(200,(.5,0,0)),decision(400,p))
                self.assertEqual(len(w),2); self.assertEqual(w[-1].position_m,(.5,0,0))

    def test_configurable_angle(self):
        c=self.make(turn_angle_deg=100); w=self.feed(c,decision(0,(0,0,0)),decision(200,(.6,0,0)),decision(400,(.6,.6,0)))
        self.assertEqual(len(w),1)

    def test_discontinuous_or_changed_frame_never_promotes(self):
        for opts in [dict(continuous=False),dict(segment=1),dict(frame='different')]:
            with self.subTest(opts=opts):
                c=self.make(); w=self.feed(c,decision(0,(0,0,0)),decision(200,(.5,0,0)),decision(400,(.5,.5,0),**opts))
                self.assertEqual(len(w),2); self.assertEqual(w[-1].decision_timestamp_ns,400*MS)
                self.assertTrue(w[-1].path_start); self.assertIsNone(w[-1].previous_waypoint_id)

    def test_unavailable_gap_clears_candidate(self):
        c=self.make(); w=self.feed(c,decision(0,(0,0,0)),decision(200,(.5,0,0)),decision(300,None),decision(400,(.5,.5,0)))
        self.assertEqual(len(w),2); self.assertTrue(w[-1].path_start)
        self.assertEqual(c.recent_decisions()[-1].state.timestamp_ns,400*MS)
        self.assertEqual(len(c.recent_decisions()),1)

    def test_pending_flags_preserved_on_promoted_edge(self):
        for options,flag in [(dict(kind='predicted'),'connection_contains_prediction'),(dict(unc=None),'connection_has_unknown_uncertainty'),(dict(stamp=50),'connection_has_noncurrent_position')]:
            with self.subTest(flag=flag):
                c=self.make(); d=decision(400,(.6,.6,0)); w=self.feed(c,decision(0,(0,0,0)),decision(100,(.2,0,0),**options),decision(200,(.6,0,0)),d)
                self.assertTrue(getattr(w[-1],flag)); self.assertFalse(getattr(c.attachment_for(d),flag))
                self.assertEqual(ReturnPlanner(c,mission_start_confirmed=True).plan(d).status,ReturnStatus.REJECTED)

    def test_uncertainty_split_correctly(self):
        c=self.make(); d=decision(400,(.6,.6,0),unc=.2); w=self.feed(c,decision(0,(0,0,0)),decision(100,(.2,0,0),unc=3.),decision(200,(.6,0,0)),d)
        self.assertEqual(w[-1].connection_max_uncertainty_m,3.)
        self.assertEqual(c.attachment_for(d).connection_max_uncertainty_m,.2)
        self.assertEqual(ReturnPlanner(c,mission_start_confirmed=True).plan(d).status,ReturnStatus.REJECTED)

    def test_no_promotion_on_predicted_or_retained_current(self):
        for opts in [dict(kind='predicted'),dict(kind='retained_measurement',stamp=200),dict(unc=None)]:
            with self.subTest(opts=opts):
                c=self.make(); w=self.feed(c,decision(0,(0,0,0)),decision(200,(.5,0,0)),decision(400,(.5,.5,0),**opts))
                self.assertEqual(len(w),1)

    def test_duplicate_retained_cannot_hide_evidence(self):
        c=self.make(); a=decision(0,(0,0,0),kind='measurement'); b=decision(100,(.4,0,0),kind='measurement')
        d=decision(400,(.4,.6,0)); w=self.feed(c,a,b,decision(200,(.4,0,0),kind='retained_measurement',stamp=100),d)
        self.assertEqual(len(w),1); self.assertTrue(c.attachment_for(d).connection_has_noncurrent_position)
        self.assertEqual(ReturnPlanner(c,mission_start_confirmed=True).plan(d).status,ReturnStatus.REJECTED)

    def test_eviction_keeps_gap_explicit(self):
        c=self.make(max_waypoints=2); d=decision(400,(.5,1.1,0)); w=self.feed(c,decision(0,(0,0,0)),decision(200,(.5,0,0)),d)
        self.assertEqual(len(w),2); self.assertTrue(w[0].mission_start); self.assertTrue(w[-1].history_truncated)
        self.assertIsNone(w[-1].previous_waypoint_id); self.assertEqual(c.to_dict()['evicted_waypoints'],1)
        self.assertEqual(ReturnPlanner(c,mission_start_confirmed=True).plan(d).status,ReturnStatus.REJECTED)

    def test_invalid_configuration(self):
        for opts in [dict(turn_angle_deg=0),dict(turn_angle_deg=181),dict(turn_angle_deg=True),dict(turn_angle_deg=float('nan')),dict(turn_min_leg_m=0),dict(turn_min_leg_m=True)]:
            with self.subTest(opts=opts),self.assertRaises(ValueError): self.make(**opts)

    def test_live_context_unchanged(self):
        c=self.make(); a=decision(0,(0,0,0)); b=decision(200,(.5,0,0)); d=decision(400,(.5,.6,0)); self.feed(c,a,b,d)
        self.assertEqual(c.recent_decisions(),(a,b,d)); self.assertIsNone(c.attachment_for(b))
        self.assertIsNone(c.attachment_for(decision(400,(.5,.6,0))))
        r=ReturnPlanner(c,mission_start_confirmed=True).plan(d); self.assertIs(r.localization_decisions[-1],d)

if __name__=='__main__': unittest.main()
