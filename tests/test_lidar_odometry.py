import unittest
from dataclasses import replace
import numpy as np
from src.navigation.health import MonitoredNavigationObservation, NavigationHealthMonitor
from src.navigation.lidar_odometry import LidarOdometry, OdometryStatus, valid_transform
from src.sensor_health import HealthState
from tests.test_navigation_health import make


def observed(t,xyz,monitor,scan_id=None):
    o=make(t); scan=replace(o.lidar,scan_id=str(t) if scan_id is None else scan_id,xyz=xyz,point_count=len(xyz))
    o=replace(o,lidar=scan)
    return MonitoredNavigationObservation(o,monitor.assess(o))


class LidarOdometryTests(unittest.TestCase):
    def setUp(self):
        self.rng=np.random.default_rng(4); self.xyz=self.rng.uniform(-4,4,(2000,3)); self.monitor=NavigationHealthMonitor()
        self.engine=LidarOdometry(overrides={'voxel_size_m':.1,'min_points':50,'max_correspondence_m':1.,'max_rmse_m':.5,'max_interval_ns':1_000_000_000})

    def test_preprocess_filters_without_mutation_and_rejects_line(self):
        points=np.vstack((self.xyz,[[0,0,0],[float('nan'),1,2]])); copy=points.copy()
        pre=self.engine.preprocess(replace(make(1).lidar,xyz=points,point_count=len(points)))
        self.assertEqual(pre.finite_nonzero_points,len(self.xyz)); np.testing.assert_equal(points,copy)
        line=np.column_stack((np.linspace(1,100,2000),np.zeros(2000),np.zeros(2000)))
        self.assertEqual(self.engine.preprocess(replace(make(1).lidar,xyz=line,point_count=len(line))).reason,'insufficient_geometry')

    def test_transform_direction_and_pose_composition(self):
        angle=.04; r=np.array([[np.cos(angle),-np.sin(angle),0],[np.sin(angle),np.cos(angle),0],[0,0,1]])
        true=np.eye(4); true[:3,:3]=r; true[:3,3]=(.12,-.07,.03)
        moving=(self.xyz-true[:3,3])@r
        first=self.engine.process(observed(1,self.xyz,self.monitor))
        second=self.engine.process(observed(1.1,moving,self.monitor))
        self.assertEqual(first.status,OdometryStatus.INITIALIZED); self.assertEqual(second.status,OdometryStatus.ACCEPTED)
        np.testing.assert_allclose(second.registration.source_to_target,true,atol=.025)
        np.testing.assert_allclose(second.local_pose,true,atol=.025)
        angle2=-.03; step=np.eye(4)
        step[:3,:3]=[[np.cos(angle2),0,np.sin(angle2)],[0,1,0],[-np.sin(angle2),0,np.cos(angle2)]]
        step[:3,3]=(.02,.11,-.04)
        expected=true@step
        self.assertGreater(np.linalg.norm(expected-step@true),.001)
        third_points=(self.xyz-expected[:3,3])@expected[:3,:3]
        third=self.engine.process(observed(1.2,third_points,self.monitor))
        self.assertEqual(third.status,OdometryStatus.ACCEPTED)
        np.testing.assert_allclose(third.local_pose,expected,atol=.025)

    def test_repeat_revision_and_failure_break_continuity(self):
        first=observed(1,self.xyz,self.monitor); self.engine.process(first)
        self.assertEqual(self.engine.process(first).status,OdometryStatus.REPEATED)
        revised=replace(first,observation=replace(first.observation,lidar=replace(first.observation.lidar,xyz=self.xyz+.1)))
        self.assertEqual(self.engine.process(revised).status,OdometryStatus.REJECTED)
        nxt=self.engine.process(observed(1.1,self.xyz+.01,self.monitor))
        self.assertEqual(nxt.status,OdometryStatus.INITIALIZED); self.assertFalse(nxt.continuity)
        missing=make(1.2); missing=replace(missing,lidar=None)
        bad=self.engine.process(MonitoredNavigationObservation(missing,self.monitor.assess(missing)))
        self.assertEqual(bad.status,OdometryStatus.REJECTED)
        self.assertIsNone(bad.local_pose)

    def test_transform_validation(self):
        self.assertTrue(valid_transform(np.eye(4)))
        x=np.eye(4); x[0,0]=2
        self.assertFalse(valid_transform(x))

    def test_point_to_plane_known_transform(self):
        engine=LidarOdometry(overrides={'method':'point_to_plane','voxel_size_m':.2,'min_points':50,'max_correspondence_m':1.,'max_rmse_m':.5,'max_interval_ns':1_000_000_000})
        engine.process(observed(1,self.xyz,self.monitor))
        result=engine.process(observed(1.1,self.xyz-np.array([.08,0,0]),self.monitor))
        self.assertEqual(result.status,OdometryStatus.ACCEPTED)
        self.assertAlmostEqual(result.local_pose[0,3],.08,delta=.035)

    def test_geometric_rejection_and_restoration_create_new_segments(self):
        first=observed(1,self.xyz,self.monitor); self.engine.process(first)
        distant=self.engine.process(observed(1.1,self.xyz+100,self.monitor))
        self.assertEqual(distant.status,OdometryStatus.REJECTED)
        self.assertEqual(distant.reason,'insufficient_overlap')
        restarted=self.engine.process(observed(1.2,self.xyz+.1,self.monitor))
        self.assertEqual(restarted.status,OdometryStatus.INITIALIZED)
        self.assertEqual(restarted.segment,1); self.assertFalse(restarted.continuity)

    def test_rejects_ineligible_and_incompatible_health(self):
        item=observed(1,self.xyz,self.monitor)
        self.assertEqual(self.engine.process(replace(item,health=replace(item.health,timestamp_ns=item.health.timestamp_ns-1))).reason,'lidar_not_eligible')
        missing=replace(item.observation,lidar=None)
        self.assertEqual(self.engine.process(MonitoredNavigationObservation(missing,self.monitor.assess(missing))).reason,'lidar_not_eligible')

    def test_out_of_order_decision_breaks_continuity(self):
        earlier=observed(1,self.xyz,self.monitor); later=observed(1.1,self.xyz+.01,self.monitor)
        self.engine.process(earlier); self.engine.process(later)
        result=self.engine.process(earlier)
        self.assertEqual(result.reason,'out_of_order_decision')
        self.assertIsNone(result.local_pose)
        new=self.engine.process(observed(1.2,self.xyz+.02,self.monitor))
        self.assertEqual(new.status,OdometryStatus.INITIALIZED)
        self.assertEqual(new.segment,1)

    def test_frozen_advancing_measurements_break_continuity_until_new_content(self):
        first=observed(1,self.xyz,self.monitor)
        initial=self.engine.process(first)
        self.assertEqual(initial.status,OdometryStatus.INITIALIZED)
        self.assertFalse(self.engine.process(first).continuity)
        moved=observed(1.1,self.xyz-.03,self.monitor)
        self.assertTrue(self.engine.process(moved).continuity)
        repeated=self.engine.process(moved)
        self.assertEqual(repeated.status,OdometryStatus.REPEATED)
        self.assertFalse(repeated.continuity)
        frozen=observed(1.2,self.xyz-.03,self.monitor)
        failure=self.engine.process(frozen)
        self.assertEqual(failure.reason,'ambiguous_repeated_scan_content')
        self.assertFalse(failure.continuity); self.assertIsNone(failure.local_pose)
        polled=self.engine.process(frozen)
        self.assertEqual(polled.status,OdometryStatus.REJECTED)
        self.assertFalse(polled.continuity); self.assertIsNone(polled.local_pose)
        again=observed(1.3,self.xyz-.03,self.monitor)
        self.assertEqual(self.engine.process(again).reason,'ambiguous_repeated_scan_content')
        restored=observed(1.4,self.xyz-.06,self.monitor)
        restarted=self.engine.process(restored)
        self.assertEqual(restarted.status,OdometryStatus.INITIALIZED)
        self.assertEqual(restarted.segment,1); self.assertFalse(restarted.continuity)
        np.testing.assert_array_equal(restarted.local_pose,np.eye(4))

    def test_content_identity_rejects_frozen_even_if_health_is_unknown(self):
        self.engine.process(observed(1,self.xyz,self.monitor))
        frozen=observed(1.1,self.xyz,self.monitor)
        sensors=tuple(replace(s,temporal_stability=HealthState.UNKNOWN) if s.modality=='lidar' else s for s in frozen.health.sensors)
        frozen=replace(frozen,health=replace(frozen.health,sensors=sensors))
        self.assertEqual(self.engine.process(frozen).reason,'ambiguous_repeated_scan_content')

    def test_health_warning_rejects_even_when_scan_digest_differs(self):
        self.engine.process(observed(1,self.xyz,self.monitor))
        item=observed(1.1,self.xyz+.01,self.monitor)
        sensors=tuple(replace(s,temporal_stability=HealthState.DEGRADED) if s.modality=='lidar' else s for s in item.health.sensors)
        result=self.engine.process(replace(item,health=replace(item.health,sensors=sensors)))
        self.assertEqual(result.reason,'ambiguous_repeated_scan_content')
        self.assertFalse(result.continuity)

    def test_retained_scan_after_interruption_does_not_restore_continuity(self):
        item=observed(1,self.xyz,self.monitor); self.engine.process(item)
        missing=make(1.1); missing=replace(missing,lidar=None)
        self.engine.process(MonitoredNavigationObservation(missing,self.monitor.assess(missing)))
        later=make(1.2); later=replace(later,lidar=item.observation.lidar)
        result=self.engine.process(MonitoredNavigationObservation(later,self.monitor.assess(later)))
        self.assertEqual(result.status,OdometryStatus.REJECTED)
        self.assertFalse(result.continuity); self.assertIsNone(result.local_pose)


if __name__=='__main__': unittest.main()
