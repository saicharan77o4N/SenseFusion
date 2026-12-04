"""Integration fixtures: known synthetic geometry, no hardware or flight claims."""
from dataclasses import replace
import json
from types import SimpleNamespace as N
import unittest

from test_alternative_route import scene
from test_spatial_coverage import NS, fixture
from src.navigation.adaptive_navigation import NavigationDecision, NavigationMode, NavigationState
from src.rescue.mission_navigation import MissionNavigation
from src.rescue.models import (MissionIdentity, EventKind, EventEvidence, InformationKind,
                               RescueEvent, SpatialReference, SpatialObservation, SpatialMethod)
from src.rescue.route_integration import ExtentMethod, HazardExtent
from src.rescue.tracking import TrackingConfig
from src.sensor_health import HealthState, Eligibility

M = MissionIdentity('integrated_demo', 'synthetic_ns', True)


def nav(t, pos=(0., 0., 0.), *, continuity=True, segment=0, kind='measurement_derived'):
    valid = pos is not None
    s = NavigationState(t, pos, 'local_0' if valid else None, t if valid else None,
                        ((1.,0.,0.),(0.,1.,0.),(0.,0.,1.)) if valid else None,
                        'local_0' if valid else None, t if valid else None, None,
                        segment if valid else None, 0. if valid else None, 0. if valid else None,
                        continuity, kind if valid else 'unavailable',
                        'measurement_derived' if valid else 'unavailable', 'lidar_origin' if valid else None)
    return NavigationDecision(s, NavigationMode.LIDAR_ONLY if valid else NavigationMode.UNAVAILABLE,
                              ('lidar',) if valid else (), (), None, False, (), ('controlled_fixture',))


def gps(t, state=HealthState.HEALTHY):
    e = N(modality='gps', decision_timestamp_ns=t, availability=state,
          freshness=HealthState.HEALTHY, validity=HealthState.HEALTHY,
          reliability=N(eligibility=Eligibility.ELIGIBLE if state==HealthState.HEALTHY else Eligibility.INELIGIBLE))
    return N(timestamp_ns=t, sensors=(e,))


def event(t, kind=EventKind.FIRE, *, pos=None, info=InformationKind.OBSERVED, name='fire'):
    ev=EventEvidence(f'{name}:{t}', t, name, 'synthetic', 'fixture', kind.value,
                     measurement_id=f'{name}:m:{t}', reliability=.95, polarity='positive')
    e=RescueEvent(f'event:{name}:{t}',M,kind,kind.value,info,t,(ev,),severity='critical')
    if pos is not None:
        ref=SpatialReference(M,'local_0','lidar_origin',0)
        e=e.with_spatial_evidence(SpatialObservation(ref,f'fix:{name}:{t}',ev.evidence_id,t,t,pos,0.,
                     SpatialMethod.SYNTHETIC_TRUTH,'independent synthetic fix'),ref)
    return e


def setup(*, obstacle=True, events=(), tracking_config=None, mission_start_confirmed=True):
    c=MissionNavigation(M, mission_start_confirmed=mission_start_confirmed, tracking_config=tracking_config)
    c.advance(M,nav(0,(6.,0.,0.),continuity=False),health=gps(0))
    d=nav(NS)
    c.advance(M,d,health=gps(NS,HealthState.UNAVAILABLE),events=events)
    _,_,e,cov=scene(obstacle=obstacle)
    return c,d,e,cov


class MissionTests(unittest.TestCase):
    def test_startup_absence_not_loss(self):
        c=MissionNavigation(M)
        s=c.advance(M,nav(0,continuity=False),health=gps(0,HealthState.UNAVAILABLE))
        self.assertEqual(s['gps_status'],'unavailable_before_healthy')
        self.assertFalse(s['return_requested'])

    def test_loss_latches_until_cancel(self):
        c,d,e,cov=setup()
        self.assertEqual(c.status()['return_trigger'],'gps_failure')
        self.assertEqual(c.status()['gps_status'],'lost_after_healthy')
        c.advance(M,nav(2*NS),health=gps(2*NS))
        self.assertTrue(c.status()['return_requested'])
        c.advance(M,nav(3*NS),health=gps(3*NS,HealthState.UNAVAILABLE),cancel_return=True)
        self.assertFalse(c.status()['return_requested'])
        c.advance(M,nav(4*NS),health=gps(4*NS,HealthState.UNAVAILABLE))
        self.assertFalse(c.status()['return_requested'])
        c.advance(M,nav(5*NS),health=gps(5*NS))
        c.advance(M,nav(6*NS),health=gps(6*NS,HealthState.UNAVAILABLE))
        self.assertTrue(c.status()['return_requested'])

    def test_recovery_gate_does_not_rearm_on_ineligible_gps(self):
        c,d,e,cov=setup()
        h=gps(2*NS)
        h.sensors[0].reliability.eligibility=Eligibility.INELIGIBLE
        s=c.advance(M,nav(2*NS),health=h,cancel_return=True)
        self.assertEqual(s['gps_status'],'degraded_or_recovering')
        s=c.advance(M,nav(3*NS),health=gps(3*NS,HealthState.UNAVAILABLE))
        self.assertFalse(s['return_requested'])

    def test_startup_ineligible_gps_not_healthy(self):
        c=MissionNavigation(M)
        h=gps(0)
        h.sensors[0].reliability.eligibility=Eligibility.INELIGIBLE
        c.advance(M,nav(0,continuity=False),health=h)
        s=c.advance(M,nav(NS),health=gps(NS,HealthState.UNAVAILABLE))
        self.assertEqual(s['gps_status'],'unavailable_before_healthy')
        self.assertFalse(s['return_requested'])

    def test_manual_and_automatic(self):
        c=MissionNavigation(M)
        c.advance(M,nav(0,continuity=False),health=gps(0))
        c.advance(M,nav(NS),health=gps(NS,HealthState.UNAVAILABLE),manual_return=True)
        self.assertEqual(c.status()['return_trigger'],'manual_and_gps_failure')

    def test_stale_health_does_not_trigger(self):
        c=MissionNavigation(M)
        c.advance(M,nav(0,continuity=False),health=gps(0))
        s=c.advance(M,nav(NS),health=gps(0,HealthState.UNAVAILABLE))
        self.assertEqual(s['gps_status'],'unknown')
        self.assertFalse(s['return_requested'])

    def test_clear_original(self):
        c,d,e,cov=setup(obstacle=False)
        r=c.assess(M,d,primary_lidar=e,coverage=cov)
        self.assertEqual(r['original_impact']['status'],'provisionally_clear')
        self.assertEqual(r['preferred_candidate'],'original')
        self.assertIsNone(r['alternative'])

    def test_obstacle_detour(self):
        c,d,e,cov=setup()
        r=json.loads(c.assess_json(M,d,primary_lidar=e,coverage=cov,include_ray_space=True))
        self.assertEqual(r['original_impact']['status'],'blocked')
        self.assertEqual(r['alternative']['status'],'provisionally_clear_alternative')
        self.assertEqual(r['alternative_impact']['status'],'provisionally_clear')
        self.assertEqual(r['preferred_candidate'],'alternative')
        self.assertEqual(r['ray_space']['confirmed_obstacle_coverage'],[])
        self.assertEqual(r['alternative']['candidate']['waypoints'][-1],r['original_route']['waypoints'][-1])

    def test_missing_independent_coverage(self):
        c,d,e,cov=setup()
        r=c.assess(M,d,primary_lidar=e)
        self.assertEqual(r['alternative']['status'],'unverified_candidate')
        self.assertEqual(r['alternative_impact']['status'],'unknown')
        self.assertIsNone(r['preferred_candidate'])

    def test_unlocalized_warning_withholds_detour_clearance(self):
        c,d,e,cov=setup(events=(event(NS),))
        r=c.assess(M,d,primary_lidar=e,coverage=cov)
        self.assertTrue(r['original_impact']['hazard_coverage_withheld'])
        self.assertTrue(r['alternative_impact']['hazard_coverage_withheld'])
        self.assertEqual(r['alternative']['status'],'unverified_candidate')
        self.assertIsNone(r['preferred_candidate'])

    def test_localized_fire_extent_detour(self):
        ev=event(NS,pos=(3.,0.,0.))
        c,d,e,cov=setup(obstacle=False,events=(ev,))
        extent=HazardExtent(1,ev.location.reference,'fire_extent',ev.evidence[0].evidence_id,NS,
                            (3.,0.,0.),.8,0.,ExtentMethod.SYNTHETIC_TRUTH,'independent synthetic boundary','critical')
        r=c.assess(M,d,primary_lidar=e,coverage=cov,hazard_extents=(extent,))
        self.assertEqual(r['original_impact']['status'],'hazardous')
        self.assertEqual(r['alternative_impact']['status'],'provisionally_clear')
        self.assertEqual(r['preferred_candidate'],'alternative')
        self.assertEqual(len(r['original_impact']['accepted_zones']),1)
        no_extent=c.assess(M,d,primary_lidar=e,coverage=cov)
        self.assertEqual(no_extent['original_impact']['status'],'unknown')
        self.assertIsNone(no_extent['preferred_candidate'])

    def test_inferred_hazard_withholds_clearance(self):
        c,d,e,cov=setup(obstacle=False,events=(event(NS,info=InformationKind.INFERRED),))
        r=c.assess(M,d,primary_lidar=e,coverage=cov)
        self.assertTrue(r['original_impact']['hazard_coverage_withheld'])
        self.assertIsNone(r['preferred_candidate'])

    def test_unknown_condition_not_new_track(self):
        c,d,e,cov=setup(obstacle=False,events=(event(NS,info=InformationKind.UNKNOWN),))
        r=c.assess(M,d,primary_lidar=e,coverage=cov)
        self.assertEqual(r['rescue_snapshot']['incidents'],[])
        self.assertEqual(r['priority']['incidents'][0]['information_kind'],'unknown')
        self.assertEqual(r['preferred_candidate'],'original') # independent coverage fixture

    def test_old_report_not_carried_forward(self):
        c,d,e,cov=setup(obstacle=False)
        self.assertEqual(c.assess(M,d,primary_lidar=e,coverage=cov)['preferred_candidate'],'original')
        newer=nav(3*NS)
        s=c.advance(M,newer)
        self.assertNotIn('preferred_candidate',s)
        with self.assertRaises(ValueError): c.assess(M,d,primary_lidar=e,coverage=cov)
        r=c.assess(M,newer,primary_lidar=e,coverage=cov)
        self.assertIsNone(r['preferred_candidate'])
        self.assertEqual(r['original_impact']['status'],'unknown')

    def test_replacement_decision_rejected(self):
        c,d,e,cov=setup()
        with self.assertRaises(ValueError): c.assess(M,replace(d),primary_lidar=e,coverage=cov)

    def test_cross_mission_rejected_without_advancing(self):
        c=MissionNavigation(M)
        other=replace(M,clock_id='other')
        d=nav(0,continuity=False)
        with self.assertRaises(ValueError): c.advance(other,d)
        with self.assertRaises(ValueError): c.advance(M,d,events=(replace(event(0),mission=other),))
        self.assertIsNone(c.status()['timestamp_ns'])
        c.advance(M,d)
        with self.assertRaises(ValueError): c.assess(other,d)

    def test_future_event_rejected(self):
        c=MissionNavigation(M)
        with self.assertRaises(ValueError): c.advance(M,nav(0,continuity=False),events=(event(NS),))
        self.assertIsNone(c.status()['timestamp_ns'])

    def test_total_localization_failure(self):
        c,d,e,cov=setup()
        lost=nav(2*NS,None,continuity=False)
        c.advance(M,lost)
        r=c.assess(M,lost,primary_lidar=e,coverage=cov)
        self.assertIsNone(r['spatial_reference'])
        self.assertEqual(r['original_route']['status'],'rejected')
        self.assertIsNone(r['preferred_candidate'])

    def test_partial_not_complete(self):
        c,d,e,cov=setup(mission_start_confirmed=False)
        r=c.assess(M,d,primary_lidar=e,coverage=cov)
        self.assertEqual(r['alternative']['candidate']['status'],'partial_segment_candidate')

    def test_history_eviction_withholds_hazard_coverage(self):
        c,d,e,cov=setup(obstacle=False, tracking_config=TrackingConfig(max_tracks=1),
                         events=(event(NS,name='a'),event(NS,kind=EventKind.PERSON,name='z')))
        r=c.assess(M,d,primary_lidar=e,coverage=cov)
        self.assertEqual(r['rescue_snapshot']['evicted_tracks'],1)
        self.assertIn('incident_history_evicted_hazard_coverage_withheld',r['coverage_guard_reasons'])
        self.assertIsNone(r['preferred_candidate'])

    def test_explicit_resolution_requires_current_decision_and_provenance(self):
        c,d,e,cov=setup(obstacle=False,events=(event(NS),))
        self.assertIsNone(c.assess(M,d,primary_lidar=e,coverage=cov)['preferred_candidate'])
        with self.assertRaises(ValueError): c.resolve_incident(M,replace(d),1,provenance='fixture')
        with self.assertRaises(ValueError): c.resolve_incident(M,d,1,provenance='')
        c.resolve_incident(M,d,1,provenance='independent synthetic confirmation')
        r=c.assess(M,d,primary_lidar=e,coverage=cov)
        self.assertEqual(r['priority']['incidents'][0]['state'],'resolved')
        self.assertEqual(r['preferred_candidate'],'original')

    def test_no_primary_lidar_no_detour(self):
        c,d,e,cov=setup()
        r=c.assess(M,d,additional_lidar_observations=(e,),coverage=cov)
        self.assertEqual(r['original_impact']['status'],'blocked')
        self.assertEqual(r['alternative']['reasons'],('current_primary_lidar_missing',))
        self.assertIsNone(r['preferred_candidate'])

    def test_empty_return_intent_reports_incidents(self):
        c=MissionNavigation(M)
        d=nav(0,continuity=False)
        c.advance(M,d,events=(event(0),))
        r=c.assess(M,d)
        self.assertIsNone(r['original_route'])
        self.assertEqual(len(r['priority']['incidents']),1)

    def test_repeat_and_conflicting_controls_rejected(self):
        c=MissionNavigation(M)
        d=nav(0,continuity=False)
        with self.assertRaises(ValueError): c.advance(M,d,manual_return=True,cancel_return=True)
        c.advance(M,d)
        with self.assertRaises(ValueError): c.advance(M,d)

if __name__=='__main__': unittest.main()
