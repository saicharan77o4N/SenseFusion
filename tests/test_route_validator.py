import json
import unittest
from dataclasses import replace
from types import SimpleNamespace as N
import numpy as np

from src.navigation.imu_motion import LidarImuExtrinsic, so3_exp
from src.navigation.return_planner import ReturnPlanner, ReturnStatus
from src.navigation.route_validator import (HazardZone, LidarEvidence, LocalizedSensorPose,
    RouteValidator, SegmentStatus, SpatialCoverage)
from src.navigation.trajectory_cache import TrajectoryCache
from src.sensor_health import Eligibility, HealthState
from tests import test_gps_lidar_alignment as alignment
from tests.test_trajectory_cache import decision


class RouteValidatorTests(unittest.TestCase):
    def setUp(self):
        self.cache=TrajectoryCache(); self.planner=ReturnPlanner(self.cache,mission_start_confirmed=True)
        self.cache.observe(self.localized_decision(1,(0,0,0),continuity=False))
        self.cache.observe(self.localized_decision(2,(1,0,0)))
        self.current=self.localized_decision(3,(2,0,0)); self.cache.observe(self.current)
        self.route=self.planner.plan(self.current); self.assertEqual(self.route.status,ReturnStatus.COMPLETE)
        self.validator=RouteValidator()
        local_from_lidar=np.eye(4)
        local_from_lidar[:3,3]=self.current.state.position_m
        self.pose=LocalizedSensorPose(3,'lidar_segment_0',0,'lidar_origin',local_from_lidar,0.,0.,True,'synthetic pose')
        self.lidar=self.evidence(np.array([[5.,5.,1.]]))
        self.obstacle_coverage=self.region('obstacle','scan',3)
        self.hazard_coverage=self.region('hazard','sensor',3)

    @staticmethod
    def localized_decision(timestamp, position, **kwargs):
        d=decision(timestamp,position,**kwargs)
        return replace(d,state=replace(d.state,orientation=tuple(map(tuple,np.eye(3))),
            orientation_kind='measurement_derived',orientation_frame=d.state.position_frame,
            orientation_timestamp_ns=timestamp,orientation_uncertainty_rad=0.))

    def evidence(self,points,*,pose=None,timestamp=3,healthy=True):
        status=HealthState.HEALTHY if healthy else HealthState.UNAVAILABLE
        scan=N(timestamp_ns=timestamp,coordinate_frame='os1_lidar',sensor_id='lidar',xyz=points,point_count=len(points))
        rel=N(eligibility=Eligibility.ELIGIBLE if healthy else Eligibility.INELIGIBLE,effective_score=1. if healthy else 0.)
        health=N(timestamp_ns=timestamp,sensors=(N(modality='lidar',decision_timestamp_ns=timestamp,measurement_timestamp_ns=timestamp,
            sensor_id='lidar',reliability=rel,availability=status,freshness=HealthState.HEALTHY,validity=HealthState.HEALTHY,
            signal_quality=HealthState.HEALTHY,temporal_stability=HealthState.HEALTHY),))
        return LidarEvidence('scan',scan,health,pose or self.pose)

    def region(self,kind,evidence_id,timestamp,**kwargs):
        base=dict(coverage_id=kind,kind=kind,timestamp_ns=timestamp,coordinate_frame='lidar_segment_0',
            position_origin='lidar_origin',segment=0,center_m=(1.,0.,0.),radius_m=5.,uncertainty_m=0.,
            evidence_id=evidence_id,provenance='synthetic surveyed coverage',fully_observed=True,source_healthy=True)
        base.update(kwargs); return SpatialCoverage(**base)

    def run_validation(self,*,lidar=None,hazards=(),coverage=None,current=None,route=None):
        return self.validator.validate(route or self.route,current or self.current,3,
            lidar_observations=(self.lidar if lidar is None else lidar,),hazard_zones=hazards,
            coverage=(self.obstacle_coverage,self.hazard_coverage) if coverage is None else coverage)

    def test_explicit_full_coverage_produces_only_provisional_clear(self):
        report=self.run_validation()
        self.assertEqual(report.status,SegmentStatus.CLEAR); self.assertEqual(report.evidence_coverage,1.)
        self.assertTrue(all(s.status==SegmentStatus.CLEAR for s in report.segments))
        self.assertIn('not_collision_free_or_safe',report.provenance)
        self.assertEqual(json.loads(report.to_json())['status'],'provisionally_clear')

    def test_new_obstacle_overrides_coverage_and_reports_clearance(self):
        evidence=self.evidence(np.array([[-.05,.1,0.],[5,5,1.]]))
        report=self.run_validation(lidar=evidence)
        self.assertEqual(report.status,SegmentStatus.BLOCKED); self.assertEqual(report.blocked_segments,(0,))
        self.assertAlmostEqual(report.segments[0].minimum_observed_clearance_m,.1)
        self.assertEqual(report.segments[0].obstacle_evidence_ids,('scan',))
        # The same evidence remains an obstacle even when coverage is missing.
        self.assertEqual(self.run_validation(lidar=evidence,coverage=()).status,SegmentStatus.BLOCKED)

    def test_localized_hazard_and_unlocalized_detection(self):
        zone=HazardZone('fire',3,'lidar_segment_0','lidar_origin',0,(1.5,.5,0),.2,.1,'high','synthetic fire zone',True)
        report=self.run_validation(hazards=(zone,))
        self.assertEqual(report.status,SegmentStatus.HAZARDOUS)
        self.assertEqual(report.segments[0].hazard_zone_ids,('fire',)); self.assertEqual(report.segments[0].hazard_severities,('high',))
        self.assertEqual(report.segments[0].hazard_details[0]['provenance'],'synthetic fire zone')
        unlocalized=replace(zone,center_m=None,spatially_localized=False,provenance='RGB detection only')
        report=self.run_validation(hazards=(unlocalized,))
        self.assertEqual(report.status,SegmentStatus.UNKNOWN)
        self.assertTrue(all(not s.hazard_zone_ids for s in report.segments))

    def test_stale_future_and_incompatible_evidence_are_unknown(self):
        too_old=replace(self.pose,timestamp_ns=3-1_000_000_001)
        stale=self.evidence(np.array([[5.,5.,1.]]),pose=too_old,timestamp=too_old.timestamp_ns)
        self.assertEqual(self.run_validation(lidar=stale).status,SegmentStatus.UNKNOWN)
        bad=self.evidence(np.array([[5.,5.,1.]]),pose=replace(self.pose,coordinate_frame='other'))
        self.assertEqual(self.run_validation(lidar=bad).status,SegmentStatus.UNKNOWN)
        future=replace(self.hazard_coverage,timestamp_ns=4)
        self.assertEqual(self.run_validation(coverage=(self.obstacle_coverage,future)).status,SegmentStatus.UNKNOWN)
        incompatible=replace(self.hazard_coverage,segment=1)
        self.assertEqual(self.run_validation(coverage=(self.obstacle_coverage,incompatible)).status,SegmentStatus.UNKNOWN)

    def test_sensor_failure_missing_coverage_and_localization_abstain(self):
        self.assertEqual(self.run_validation(lidar=self.evidence(np.array([[5.,5.,1.]]),healthy=False)).status,SegmentStatus.UNKNOWN)
        self.assertEqual(self.run_validation(coverage=(self.obstacle_coverage,)).status,SegmentStatus.UNKNOWN)
        partial=replace(self.obstacle_coverage,radius_m=1.)
        report=self.run_validation(coverage=(partial,self.hazard_coverage))
        self.assertEqual(report.status,SegmentStatus.UNKNOWN); self.assertLess(report.evidence_coverage,1.)
        bad=replace(self.current,state=replace(self.current.state,position_m=None))
        self.assertEqual(self.run_validation(current=bad).status,SegmentStatus.UNKNOWN)
        self.assertEqual(self.run_validation(coverage=(replace(self.obstacle_coverage,source_healthy=False),self.hazard_coverage)).status,SegmentStatus.UNKNOWN)

    def test_imu_pose_uses_extrinsic_rotation_and_lever_arm(self):
        imu_from_lidar=np.eye(4); imu_from_lidar[:3,:3]=so3_exp((0,0,-np.pi/2))
        imu_from_lidar[:3,3]=(0,-1,0)
        ext=LidarImuExtrinsic(imu_from_lidar,np.linalg.inv(imu_from_lidar),'synthetic')
        pose=self.pose.local_from_origin@ext.lidar_from_imu
        evidence=self.evidence(np.array([[-.5,0.,0.]]),pose=replace(self.pose,pose_origin='imu_origin',local_from_origin=pose))
        evidence=replace(evidence,extrinsic=ext,extrinsic_confirmed=True)
        report=self.run_validation(lidar=evidence)
        self.assertEqual(report.status,SegmentStatus.BLOCKED)
        self.assertAlmostEqual(report.minimum_observed_clearance_m,0.,places=8)
        self.assertEqual(self.run_validation(lidar=replace(evidence,extrinsic_confirmed=False)).status,SegmentStatus.UNKNOWN)

    def test_partial_coverage_union_does_not_hide_gap(self):
        c1=self.region('obstacle','scan',3,coverage_id='one',center_m=(0.,0.,0.),radius_m=1.1)
        c2=self.region('obstacle','scan',3,coverage_id='two',center_m=(2.,0.,0.),radius_m=1.1)
        result=self.run_validation(coverage=(c1,c2,self.hazard_coverage))
        self.assertEqual(result.status,SegmentStatus.UNKNOWN)
        self.assertLess(result.evidence_coverage,1.)

    def test_pose_uncertainty_expands_obstacle_margin(self):
        points=np.array([[-.2,1.,0.]])
        self.assertEqual(self.run_validation(lidar=self.evidence(points)).status,SegmentStatus.CLEAR)
        uncertain=replace(self.pose,position_uncertainty_m=.4)
        self.assertEqual(self.run_validation(lidar=self.evidence(points,pose=uncertain)).status,SegmentStatus.BLOCKED)

    def test_stale_or_frame_incompatible_hazard_cannot_imply_clearance(self):
        zone=HazardZone('fire',3,'lidar_segment_0','lidar_origin',0,(10,10,0),.2,.1,'medium','synthetic',True)
        self.assertEqual(self.run_validation(hazards=(replace(zone,timestamp_ns=-1),)).status,SegmentStatus.UNKNOWN)
        self.assertEqual(self.run_validation(hazards=(replace(zone,coordinate_frame='gps'),)).status,SegmentStatus.UNKNOWN)

    def test_empty_returns_and_unconfirmed_coverage_remain_unknown(self):
        evidence=self.evidence(np.empty((0,3)))
        self.assertEqual(self.run_validation(lidar=evidence).status,SegmentStatus.UNKNOWN)
        uncovered=replace(self.hazard_coverage,fully_observed=False)
        self.assertEqual(self.run_validation(coverage=(self.obstacle_coverage,uncovered)).status,SegmentStatus.UNKNOWN)

    def test_displaced_lidar_pose_cannot_clear_an_obstacle_on_the_route(self):
        scan=self.evidence(np.array([[-1.,0.,0.]]))
        self.assertEqual(self.run_validation(lidar=scan).status,SegmentStatus.BLOCKED)
        wrong=replace(scan,pose=replace(self.pose,local_from_origin=np.eye(4)))
        report=self.run_validation(lidar=wrong)
        self.assertEqual(report.status,SegmentStatus.UNKNOWN)
        self.assertIsNone(report.minimum_observed_clearance_m)
        self.assertEqual(report.evidence_coverage,0.)

    def test_same_timestamp_replacement_cannot_requalify_route(self):
        for changes in ({'position_kind':'predicted'},{'position_uncertainty_m':2.1}):
            with self.subTest(changes=changes):
                other=replace(self.current,state=replace(self.current.state,**changes))
                self.assertEqual(self.run_validation(current=other).status,SegmentStatus.UNKNOWN)

    def test_conflicting_lidar_ids_preserve_obstacle_and_disable_coverage_in_both_orders(self):
        near=self.evidence(np.array([[-1.,0.,0.]]))
        reports=[self.validator.validate(self.route,self.current,3,lidar_observations=pair,
            coverage=(self.obstacle_coverage,self.hazard_coverage))
            for pair in ((self.lidar,near),(near,self.lidar))]
        self.assertEqual(reports[0].to_dict(),reports[1].to_dict())
        self.assertEqual(reports[0].status,SegmentStatus.BLOCKED)
        self.assertIn('duplicate_lidar_evidence_id',reports[0].reasons)
        self.assertEqual(reports[0].evidence_coverage,0.)

    def test_orientation_must_be_available_and_match_at_scan_time(self):
        wrong_rotation=self.pose.local_from_origin.copy()
        wrong_rotation[:3,:3]=so3_exp((0,0,np.pi))
        wrong=replace(self.lidar,pose=replace(self.pose,local_from_origin=wrong_rotation))
        self.assertEqual(self.run_validation(lidar=wrong).status,SegmentStatus.UNKNOWN)
        for changes in ({'orientation':None},{'orientation_frame':'other'},
                        {'orientation_timestamp_ns':2},{'orientation_kind':'predicted'},
                        {'orientation_uncertainty_rad':None}):
            with self.subTest(changes=changes):
                cache=TrajectoryCache()
                cache.observe(self.localized_decision(1,(0,0,0),continuity=False))
                current=replace(self.current,state=replace(self.current.state,**changes))
                cache.observe(current)
                route=ReturnPlanner(cache,mission_start_confirmed=True).plan(current)
                report=self.run_validation(route=route,current=current)
                self.assertIn('scan_time_navigation_pose_unavailable',report.reasons)
                self.assertEqual(report.status,SegmentStatus.UNKNOWN)

    def test_recent_unsampled_scan_uses_its_own_pose_and_uncertainty(self):
        prior=self.localized_decision(4,(2.1,0,0))
        prior=replace(prior,state=replace(prior.state,orientation_uncertainty_rad=.2))
        self.assertIsNone(self.cache.observe(prior))
        current=self.localized_decision(5,(3.5,0,0))
        self.cache.observe(current)
        route=self.planner.plan(current)
        self.assertNotIn('localization_decisions',json.loads(route.to_json()))
        transform=np.eye(4); transform[:3,3]=prior.state.position_m
        pose=replace(self.pose,timestamp_ns=4,local_from_origin=transform)
        scan=self.evidence(np.array([[-1.,1.,0.]]),timestamp=4,pose=pose)
        report=self.validator.validate(route,current,5,lidar_observations=(scan,))
        self.assertEqual(report.status,SegmentStatus.BLOCKED)
        self.assertAlmostEqual(report.minimum_observed_clearance_m,1.)
        wrong=replace(pose,local_from_origin=self.pose.local_from_origin)
        report=self.validator.validate(route,current,5,lidar_observations=(replace(scan,pose=wrong),))
        self.assertEqual(report.status,SegmentStatus.UNKNOWN)

    def test_retained_gps_correction_is_required_for_scan_projection(self):
        harness=alignment.CorrectionIntegrationTests(); harness.setUp()
        cache=TrajectoryCache()
        for i,point in enumerate(alignment.POINTS[:7],1):
            p=np.asarray(point,dtype=float)
            gps_position=alignment.R@(p+(np.array((.3,0,0)) if i==7 else 0))+alignment.T
            cache.observe(harness.step(i,p,alignment.gps(i,gps_position,stamp=i*100_000_000),continuous=i>1))
        current=harness.step(8,p)
        self.assertIn('gps_correction_retained',current.provenance)
        self.assertGreater(np.linalg.norm(current.state.position_m-p),.01)
        cache.observe(current)
        route=ReturnPlanner(cache,mission_start_confirmed=True).plan(current)
        self.assertEqual(route.status,ReturnStatus.COMPLETE)
        now=current.state.timestamp_ns
        transform=np.eye(4); transform[:3,3]=current.state.position_m
        pose=replace(self.pose,timestamp_ns=now,local_from_origin=transform)
        delta=np.asarray(route.waypoints[-1].position_m)-current.state.position_m
        scan=self.evidence(delta[None,:],timestamp=now,pose=pose)
        report=self.validator.validate(route,current,now,lidar_observations=(scan,))
        self.assertEqual(report.status,SegmentStatus.BLOCKED)
        self.assertAlmostEqual(report.minimum_observed_clearance_m,0.)
        raw=transform.copy(); raw[:3,3]=p
        wrong=replace(scan,pose=replace(pose,local_from_origin=raw))
        report=self.validator.validate(route,current,now,lidar_observations=(wrong,))
        self.assertIn('lidar_pose_disagrees_with_navigation',report.reasons)
        self.assertEqual(report.status,SegmentStatus.UNKNOWN)


if __name__=='__main__': unittest.main()
