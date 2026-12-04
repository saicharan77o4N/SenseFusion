"""Controlled route proposals through real ray-space and validator code."""
from dataclasses import replace
import json
import math
import unittest

from test_spatial_coverage import fixture, NS
from src.navigation.alternative_route import AlternativeConfig, AlternativeReturnPlanner
from src.navigation.return_planner import ReturnPoint, ReturnRoute, ReturnStatus
from src.navigation.route_validator import HazardZone, SpatialCoverage, SegmentStatus


def scene(*, obstacle=True, goal=(6.,0.,0.), dense=True, status=ReturnStatus.COMPLETE):
    # Labeled synthetic planar fan with returns outside the requested detour.
    # The search itself operates in 3D. Coverage, when present, is a separate
    # synthetic attestation, never derived from these rays.
    points=[(12*math.cos(i*math.pi/180),12*math.sin(i*math.pi/180),0.) for i in range(360)] if dense else [(12.,0.,0.)]
    if obstacle: points.append((3.,.45,0.))
    e,d=fixture(points)
    a=ReturnPoint((0.,0.,0.),'local_0','lidar_origin',0,NS,'measurement_derived',0.,('lidar',),None)
    b=replace(a,position_m=goal,position_timestamp_ns=0,waypoint_id=1)
    route=ReturnRoute(status,'manual',NS,(a,b),math.dist(a.position_m,b.position_m),0.,(),(),(d,))
    coverage=tuple(SpatialCoverage('coverage:'+k,k,NS,'local_0','lidar_origin',0,(3.,0.,0.),10.,0.,
                e.evidence_id if k=='obstacle' else 'survey','independent synthetic fixture',True,True)
                for k in ('obstacle','hazard'))
    return route,d,e,coverage


class AlternativeTests(unittest.TestCase):
    def setUp(self): self.planner=AlternativeReturnPlanner()

    def test_blocked_detour_with_independent_coverage(self):
        r,d,e,c=scene()
        v=self.planner.plan(r,d,e,coverage=c)
        self.assertEqual(v.original_validation.status,SegmentStatus.BLOCKED)
        self.assertEqual(v.status,'provisionally_clear_alternative')
        self.assertEqual(v.candidate_validation.status,SegmentStatus.CLEAR)
        self.assertEqual(v.candidate.waypoints[0],r.waypoints[0])
        self.assertEqual(v.candidate.waypoints[-1],r.waypoints[-1])
        self.assertTrue(all(p.position_kind=='planned_candidate' and p.waypoint_id is None for p in v.candidate.waypoints[1:-1]))
        self.assertGreater(v.candidate.distance_m,r.distance_m)
        self.assertIs(v.candidate.localization_decisions[-1],d)
        self.assertEqual(json.loads(v.to_json())['ray_space']['confirmed_obstacle_coverage'],[])

    def test_no_coverage_no_clearance(self):
        r,d,e,c=scene()
        v=self.planner.plan(r,d,e)
        self.assertEqual(v.status,'unverified_candidate')
        self.assertEqual(v.candidate_validation.status,SegmentStatus.UNKNOWN)
        self.assertEqual(v.candidate_validation.evidence_coverage,0.)

    def test_missing_hazard_coverage(self):
        r,d,e,c=scene()
        v=self.planner.plan(r,d,e,coverage=c[:1])
        self.assertEqual(v.status,'unverified_candidate')
        self.assertEqual(v.candidate_validation.status,SegmentStatus.UNKNOWN)

    def test_hazard_detour(self):
        r,d,e,c=scene(obstacle=False)
        h=HazardZone('fire',NS,'local_0','lidar_origin',0,(3.,0.,0.),.8,0.,'critical','synthetic fixture',True)
        v=self.planner.plan(r,d,e,hazard_zones=(h,),coverage=c)
        self.assertEqual(v.original_validation.status,SegmentStatus.HAZARDOUS)
        self.assertEqual(v.status,'provisionally_clear_alternative')

    def test_partial_stays_partial(self):
        r,d,e,c=scene(status=ReturnStatus.PARTIAL)
        v=self.planner.plan(r,d,e,coverage=c)
        self.assertEqual(v.candidate.status,ReturnStatus.PARTIAL)
        self.assertEqual(v.candidate.waypoints[-1],r.waypoints[-1])

    def test_sparse_rays_no_route(self):
        r,d,e,c=scene(dense=False)
        v=self.planner.plan(r,d,e,coverage=c)
        self.assertEqual(v.status,'no_supported_alternative')
        self.assertIsNone(v.candidate)

    def test_unknown_original_does_not_trigger(self):
        r,d,e,c=scene(obstacle=False)
        self.assertEqual(self.planner.plan(r,d,e).status,'original_unknown')

    def test_clear_original_no_detour(self):
        r,d,e,c=scene(obstacle=False)
        self.assertEqual(self.planner.plan(r,d,e,coverage=c).status,'original_provisionally_clear')

    def test_blocked_goal_no_alternative(self):
        r,d,e,c=scene(goal=(3.,.45,0.))
        v=self.planner.plan(r,d,e,coverage=c)
        self.assertEqual(v.status,'no_supported_alternative')
        self.assertIsNone(v.candidate)

    def test_budget_exhaustion(self):
        r,d,e,c=scene()
        v=AlternativeReturnPlanner(AlternativeConfig(max_expansions=1)).plan(r,d,e,coverage=c)
        self.assertEqual(v.status,'no_supported_alternative')
        self.assertIn('search_budget_exhausted',v.reasons)

    def test_segment_budget(self):
        r,d,e,c=scene()
        v=AlternativeReturnPlanner(AlternativeConfig(max_segments=1)).plan(r,d,e,coverage=c)
        self.assertIn('candidate_segment_budget_exceeded',v.reasons)
        self.assertIsNone(v.candidate)

    def test_replacement_decision_not_admitted(self):
        r,d,e,c=scene()
        from types import SimpleNamespace as N
        v=self.planner.plan(r,N(**vars(d)),e,coverage=c)
        self.assertEqual(v.status,'original_unknown')
        self.assertIsNone(v.candidate)

    def test_duplicate_evidence_never_clear(self):
        r,d,e,c=scene()
        v=self.planner.plan(r,d,e,additional_lidar_observations=(e,),coverage=c)
        self.assertEqual(v.status,'unverified_candidate')
        self.assertIn('duplicate_lidar_evidence_id',v.candidate_validation.reasons)

    def test_stale_scan_with_hazard(self):
        r,d,e,c=scene(obstacle=False)
        e.scan.timestamp_ns=NS-1
        h=HazardZone('fire',NS,'local_0','lidar_origin',0,(3.,0.,0.),.8,0.,'critical','synthetic fixture',True)
        v=self.planner.plan(r,d,e,hazard_zones=(h,),coverage=c)
        self.assertEqual(v.status,'no_supported_alternative')
        self.assertIn('current_ray_space_unavailable',v.reasons)

    def test_deterministic(self):
        r,d,e,c=scene()
        self.assertEqual(self.planner.plan(r,d,e,coverage=c).to_json(),self.planner.plan(r,d,e,coverage=c).to_json())

    def test_vertical_detour(self):
        r,d,e,c=scene()
        e.scan.xyz = e.scan.xyz[:, [0,2,1]].copy()
        v=self.planner.plan(r,d,e,coverage=c)
        self.assertEqual(v.status,'provisionally_clear_alternative')
        self.assertTrue(any(abs(p.position_m[2])>.5 for p in v.candidate.waypoints))

    def test_exact_offcenter_anchor_preserved(self):
        r,d,e,c=scene(goal=(6.1,0.,0.))
        v=self.planner.plan(r,d,e,coverage=c)
        self.assertEqual(v.status,'provisionally_clear_alternative')
        self.assertEqual(v.candidate.waypoints[-1],r.waypoints[-1])
        self.assertEqual(v.candidate.waypoints[-2].position_m,(6.,0.,0.))

    def test_final_validation_rejects_other_scan_obstacle(self):
        r,d,e,c=scene()
        candidate=self.planner.plan(r,d,e,coverage=c).candidate
        extra,_=fixture([candidate.waypoints[1].position_m])
        extra=replace(extra,evidence_id='other-current-scan')
        v=self.planner.plan(r,d,e,additional_lidar_observations=(extra,),coverage=c)
        self.assertEqual(v.status,'no_supported_alternative')
        self.assertIsNone(v.candidate)
        self.assertEqual(v.candidate_validation.status,SegmentStatus.BLOCKED)

    def test_occluded_anchor_not_invented(self):
        r,d,e,c=scene()
        e.scan.xyz[-1] = (3.,0.,0.)
        v=self.planner.plan(r,d,e,coverage=c)
        self.assertEqual(v.status,'no_supported_alternative')
        self.assertIn('start_or_anchor_not_ray_supported',v.reasons)

    def test_invalid_config(self):
        for kw in ({'max_expansions':0},{'max_segments':True},{'max_hit_checks':5000001}):
            with self.assertRaises(ValueError): AlternativeConfig(**kw)


if __name__=='__main__': unittest.main()
