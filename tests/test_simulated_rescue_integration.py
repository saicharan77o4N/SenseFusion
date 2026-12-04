"""Controlled odometry for portable integration tests; real sensors and fusion."""
from dataclasses import replace
import json
import math
import unittest

import numpy as np

from src.rescue import MissionIdentity, EventKind, InformationKind, SpatialMethod, events_from_fusion
from src.simulation import SimulatedSensors
from src.simulation.navigation import SimulatedNavigation
from src.simulation.perception import SimulatedPerception
from src.simulation.rescue_integration import SimulatedRescueIntegration, localize_events
from src.simulation.sensors import NS
import test_simulated_navigation as nav_tests
from test_simulated_navigation import ControlledOdometry


def replace_rgb(poll, fn):
    old = next(d for d in poll.updates if d.modality == 'rgb')
    new = replace(old, measurement=fn(old.measurement))
    return replace(poll, updates=tuple(new if d.modality == 'rgb' else d for d in poll.updates),
                   latest=tuple(new if d.modality == 'rgb' else d for d in poll.latest))


class SimulatedRescueTests(unittest.TestCase):
    def setUp(self):
        self.mission = MissionIdentity('industrial_fire_37a', 'test-clock', True)

    def bridge(self):
        nav = SimulatedNavigation(); nav.engine.odometry = ControlledOdometry()
        return SimulatedRescueIntegration(self.mission, navigation=nav)

    def source(self, failures=(), rates=None):
        # Reuse the existing fixture builder, without constructing a test case.
        return nav_tests.SimulatedNavigationTests.source(self, failures, rates)

    def initial(self, transform=None):
        p = self.source().poll(0)
        if transform: p = transform(p)
        bridge = self.bridge()
        return p, bridge, bridge.process(p)

    def replay(self, source, bridge, end, **controls):
        last = None
        while (t := source.next_sample_ns()) is not None and t <= end:
            tick = bridge.process(source.poll(t), **(controls if t == end else {}))
            if tick is not None: last = tick
        return last

    def person(self, tick):
        return next(e for e in tick.events if e.kind == EventKind.PERSON and e.information_kind == InformationKind.OBSERVED)

    def test_visible_person_localizes_in_published_local_frame(self):
        poll, bridge, tick = self.initial()
        event = self.person(tick)
        self.assertIsNotNone(event.location)
        self.assertEqual(event.location.method, SpatialMethod.RANGE_BEARING)
        self.assertEqual(event.location.reference.mission, self.mission)
        cue, = next(d.measurement.target_ranges for d in poll.latest if d.modality == 'rgb')
        np.testing.assert_allclose(event.location.position_m, cue.body_vector_m)
        self.assertGreater(event.location.uncertainty_m, cue.uncertainty_m)
        report = bridge.assess(tick)
        self.assertTrue(report['rescue_snapshot']['spatial_layers'])
        json.dumps(report, allow_nan=False)

    def test_range_cues_deterministic_and_no_hidden_target_ids(self):
        a,b = (next(d.measurement.target_ranges for d in SimulatedSensors().poll(0).latest if d.modality=='rgb') for _ in range(2))
        self.assertEqual(a,b); self.assertEqual(len(a),1)
        self.assertNotIn('worker_', repr(a)); self.assertNotIn('facility_z_up',repr(a))
        self.assertGreater(a[0].body_vector_m[0],0)

    def test_measured_rotation_translation(self):
        poll, bridge, tick = self.initial()
        nav = tick.navigation; state = nav.decision.state
        rotation = ((0.,-1.,0.),(1.,0.,0.),(0.,0.,1.))
        pose = replace(state, position_m=(3.,4.,5.), orientation=rotation)
        nav = replace(nav,decision=replace(nav.decision,state=pose))
        original = events_from_fusion(tick.perception.fused,self.mission,missing=tick.perception.missing)
        events = localize_events(original,self.mission,poll,nav)
        event = next(e for e in events if e.kind==EventKind.PERSON and e.location)
        cue, = next(d.measurement.target_ranges for d in poll.latest if d.modality=='rgb')
        np.testing.assert_allclose(event.location.position_m, np.asarray(rotation) @ cue.body_vector_m + (3.,4.,5.))

    def test_localized_fire_point_does_not_create_hazard_volume(self):
        def fixture(m):
            # Explicit controlled visible-fire measurement, not environment truth.
            detection = replace(m.payload.detections[0], label='fire', class_id=1)
            cue = replace(m.target_ranges[0], semantic='fire', detection_id='sim_rgb_fire:0',
                          measurement_id=f'{m.measurement_id}:range:sim_rgb_fire:0')
            return replace(m,payload=replace(m.payload,detections=(detection,)),target_ranges=(cue,))
        _,bridge,tick=self.initial(lambda p:replace_rgb(p,fixture))
        e=next(e for e in tick.events if e.kind==EventKind.FIRE and e.information_kind==InformationKind.OBSERVED)
        self.assertIsNotNone(e.location)
        # Start a second independent fixture with manual return already requested.
        poll=replace_rgb(SimulatedSensors().poll(0),fixture)
        b=self.bridge();tick=b.process(poll,manual_return=True)
        impact=b.assess(tick)['original_impact']
        self.assertEqual(impact['accepted_zones'],[])
        self.assertTrue(impact['hazard_coverage_withheld'])
        self.assertTrue(any(w['reason']=='hazard_extent_missing' for w in impact['warnings']))

    def test_missing_cue_stays_unlocalized(self):
        _,_,tick=self.initial(lambda p:replace_rgb(p,lambda m:replace(m,target_ranges=())))
        self.assertIsNone(self.person(tick).location)

    def test_duplicate_or_invalid_cues_rejected(self):
        transforms = (lambda c:(c,c), lambda c:(replace(c,timestamp_ns=1),),
            lambda c:(replace(c,measurement_id='wrong'),),lambda c:(replace(c,bbox_xyxy=(0.,0.,1.,1.)),),
            lambda c:(replace(c,body_vector_m=(math.nan,0.,0.)),), lambda c:(replace(c,uncertainty_m=0.),))
        for fn in transforms:
            with self.subTest(transform=fn):
                _,_,tick=self.initial(lambda p:replace_rgb(p,lambda m:replace(m,target_ranges=fn(m.target_ranges[0]))))
                self.assertIsNone(self.person(tick).location)

    def test_rgb_noise_or_blackout_no_spatial_measurement(self):
        for mode in ('noise','blackout','unavailable'):
            with self.subTest(mode=mode):
                s=self.source([('rgb',mode,0,NS)])
                poll=s.poll(0); tick=self.bridge().process(poll)
                self.assertFalse(any(e.location for e in tick.events))
                m=next(d.measurement for d in poll.latest if d.modality=='rgb')
                self.assertTrue(m is None or not m.target_ranges)

    def test_lidar_outage_no_location_even_with_gps(self):
        s=self.source([('lidar','unavailable',0,NS)])
        tick=self.bridge().process(s.poll(0))
        self.assertIsNone(self.person(tick).location)

    def test_inference_not_localized(self):
        from src.simulation.sensors import AcousticCue
        s=self.source([('rgb','unavailable',0,NS)])
        poll=s.poll(0)
        old=next(d for d in poll.updates if d.modality=='audio')
        new=replace(old,measurement=replace(old.measurement,payload=(AcousticCue('distress',.8),)))
        poll=replace(poll,updates=tuple(new if d.modality=='audio' else d for d in poll.updates),latest=tuple(new if d.modality=='audio' else d for d in poll.latest))
        tick=self.bridge().process(poll)
        e=next(e for e in tick.events if e.kind==EventKind.PERSON)
        self.assertEqual(e.information_kind,InformationKind.INFERRED); self.assertIsNone(e.location)

    def test_stale_tick_and_foreign_event_rejected(self):
        s=self.source(); bridge=self.bridge(); p=s.poll(0); tick=bridge.process(p)
        with self.assertRaises(ValueError): localize_events(tick.events,replace(self.mission,clock_id='foreign'),p,tick.navigation)
        self.replay(s,bridge,NS//10)
        with self.assertRaises(ValueError): bridge.assess(tick)

    def test_no_coverage_even_with_ray_space_and_return(self):
        bridge=self.bridge(); tick=self.replay(self.source(),bridge,NS,manual_return=True)
        report=bridge.assess(tick)
        self.assertIsNone(report['preferred_candidate'])
        self.assertNotEqual(report['original_impact']['status'],'provisionally_clear')
        self.assertEqual(report['original_impact']['accepted_zones'],[])
        self.assertTrue(report['return_requested'])

    def test_gps_loss_and_cancel(self):
        s=self.source([('gps','unavailable',NS//5,NS)])
        bridge=self.bridge(); tick=self.replay(s,bridge,NS//2)
        self.assertTrue(tick.status['return_requested']);self.assertEqual(tick.status['return_trigger'],'gps_failure')
        tick=self.replay(s,bridge,6*NS//10,cancel_return=True)
        self.assertFalse(tick.status['return_requested'])

    def test_total_navigation_outage_and_perception_still_runs(self):
        s=self.source([(m,'unavailable',NS//5,NS) for m in ('gps','lidar','imu')]);bridge=self.bridge()
        tick=self.replay(s,bridge,NS//2,manual_return=True)
        self.assertIsNone(tick.navigation.decision.state.position_m)
        self.assertIsNotNone(tick.perception)
        self.assertFalse(any(e.location for e in tick.events))
        self.assertIsNone(bridge.assess(tick)['preferred_candidate'])

    def test_incompatible_cadence_rejected(self):
        s=self.source(rates={'rgb':20});bridge=self.bridge()
        bridge.process(s.poll(0))
        with self.assertRaisesRegex(ValueError,'coincide'):
            self.replay(s,bridge,NS//10)

    def test_mission_must_be_synthetic(self):
        with self.assertRaises(ValueError): SimulatedRescueIntegration(replace(self.mission,synthetic=False))

    def test_restarts_have_independent_clock_references(self):
        p=SimulatedSensors().poll(0)
        first=self.bridge().process(p)
        self.mission=replace(self.mission,clock_id='restart')
        second=self.bridge().process(p)
        self.assertNotEqual(self.person(first).location.reference,self.person(second).location.reference)
        self.assertNotEqual(self.person(first).event_id,self.person(second).event_id)


if __name__=='__main__': unittest.main()
