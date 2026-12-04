import unittest
from types import SimpleNamespace as N
import numpy as np

from src.navigation.gps_lidar_alignment import GpsLidarAlignment
from src.navigation.adaptive_navigation import AdaptiveNavigationEngine
from src.navigation.imu_motion import LidarImuExtrinsic, so3_exp
from src.navigation.lidar_odometry import OdometryStatus
from tests.test_adaptive_navigation import StubImu, ControlledOdometry, health, odometry_result


POINTS=((0,0,0),(2,0,0),(2,2,0),(0,2,0),(1,1,1),(3,1,1),(-1,1,.5),(1,3,.5))
R=so3_exp((.2,-.1,.4)); T=np.array((4.,-3.,2.))


def gps(i,position,*,stamp=None,std=.1):
    return N(measurement_id=str(i),timestamp_ns=i if stamp is None else stamp,position_m=tuple(position),
             horizontal_std_m=std,vertical_std_m=std,coordinate_frame='gps_world')


class AlignmentTests(unittest.TestCase):
    def test_known_transform_and_noisy_measurements(self):
        aligner=GpsLidarAlignment(origins_compatible=True)
        for i,p in enumerate(POINTS):
            p=np.asarray(p); aligner.add_lidar(i,0,p,continuous=i>0)
            noise=np.array((.01*(-1)**i,0.,0.))
            aligner.observe(gps(i,R@p+T+noise),decision_timestamp_ns=i,reliability=1.)
        self.assertIsNotNone(aligner.alignment)
        np.testing.assert_allclose(aligner.alignment.rotation,R,atol=.01)
        np.testing.assert_allclose(aligner.alignment.translation,T,atol=.02)
        self.assertLess(aligner.alignment.rmse_m,.02)

    def test_motion_duplicate_timing_and_origin_gates(self):
        aligner=GpsLidarAlignment(origins_compatible=True)
        for i in range(8):
            p=np.array((i,0,0)); aligner.add_lidar(i,0,p,continuous=i>0)
            aligner.observe(gps(i,R@p+T),decision_timestamp_ns=i,reliability=1.)
        self.assertIsNone(aligner.alignment); self.assertEqual(aligner.reason,'insufficient_motion_or_geometry')
        self.assertFalse(aligner.observe(gps(7,R@p+T),decision_timestamp_ns=8,reliability=1.))
        self.assertFalse(aligner.observe(gps(9,T,stamp=9),decision_timestamp_ns=9,reliability=1.))
        self.assertEqual(aligner.reason,'no_exact_causal_lidar_pose')
        self.assertFalse(aligner.observe(gps(0,T),decision_timestamp_ns=-1,reliability=1.))
        incompatible=GpsLidarAlignment()
        incompatible.add_lidar(0,0,(0,0,0),continuous=False)
        self.assertFalse(incompatible.observe(gps(0,T),decision_timestamp_ns=0,reliability=1.))
        self.assertEqual(incompatible.reason,'unverified_sensor_origins')

    def test_large_residual_rejected_and_segment_resets(self):
        aligner=GpsLidarAlignment(origins_compatible=True)
        for i,p in enumerate(POINTS):
            p=np.asarray(p); aligner.add_lidar(i,0,p,continuous=i>0)
            aligner.observe(gps(i,R@p+T+np.array((2*(-1)**i,0,0))),decision_timestamp_ns=i,reliability=1.)
        self.assertIsNone(aligner.alignment); self.assertEqual(aligner.reason,'alignment_residual_too_large')
        aligner.add_lidar(10,1,(0,0,0),continuous=False)
        self.assertEqual(len(aligner.pairs),0); self.assertIsNone(aligner.alignment)


class CorrectionIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.odom=ControlledOdometry(); self.imu=StubImu()
        self.engine=AdaptiveNavigationEngine(odometry=self.odom,imu=self.imu,
            extrinsic=LidarImuExtrinsic(np.eye(4),np.eye(4),'test'),gps_lidar_origins_compatible=True)

    def step(self,i,p,g=None,*,segment=0,reliability=1.,continuous=True):
        t=i*100_000_000; pose=np.eye(4); pose[:3,3]=p
        self.odom.result=odometry_result(t,status=OdometryStatus.ACCEPTED if continuous else OdometryStatus.INITIALIZED,
                                         segment=segment,pose=pose,continuity=continuous)
        selection=None if g is None else N(reading=g,age_ns=t-g.timestamp_ns,state='new')
        sensors=[health('gps',t,t,g is not None),health('lidar',t,t),health('imu',t,t)]
        sensors[0].reliability.effective_score=reliability if g is not None else 0.
        return self.engine.process(N(observation=N(timestamp_ns=t,gps=selection),health=N(timestamp_ns=t,sensors=sensors)))

    def test_correction_is_bounded_and_segment_change_invalidates(self):
        for i,p in enumerate(POINTS[:6],1):
            t=i*100_000_000; p=np.asarray(p,dtype=float)
            result=self.step(i,p,gps(i,R@p+T,stamp=t),continuous=i>1)
        self.assertIsNotNone(self.engine.aligner.alignment)
        p=np.asarray(POINTS[6]); t=700_000_000
        before=self.engine.position_correction.copy()
        result=self.step(7,p,gps(7,R@(p+np.array((.3,0,0)))+T,stamp=t))
        change=self.engine.position_correction-before
        self.assertGreater(np.linalg.norm(change),0); self.assertLessEqual(np.linalg.norm(change),.05+1e-12)
        self.assertEqual(result.state.position_kind,'corrected'); self.assertEqual(result.state.position_frame,'lidar_segment_0')
        held=self.engine.position_correction.copy()
        self.step(8,POINTS[7]); np.testing.assert_allclose(self.engine.position_correction,held)
        result=self.step(9,(0,0,0),segment=1,continuous=False)
        self.assertIsNone(self.engine.aligner.alignment); np.testing.assert_allclose(self.engine.position_correction,0)
        self.assertEqual(result.state.position_frame,'lidar_segment_1')

    def test_unverified_origins_leave_frames_separate(self):
        self.engine.aligner.origins_compatible=False
        for i,p in enumerate(POINTS,1):
            t=i*100_000_000; p=np.asarray(p)
            result=self.step(i,p,gps(i,R@p+T,stamp=t),continuous=i>1)
        self.assertIsNone(self.engine.aligner.alignment)
        self.assertEqual(result.state.position_frame,'lidar_segment_0')
        self.assertIn('gps_and_local_frames_not_aligned',result.reasons)

    def test_recovery_uses_distinct_gps_and_reliability_limits_step(self):
        for i,p in enumerate(POINTS[:6],1):
            t=i*100_000_000; p=np.asarray(p,dtype=float)
            self.step(i,p,gps(i,R@p+T,stamp=t),continuous=i>1)
        self.step(7,POINTS[6])
        prior=self.engine.position_correction.copy(); p=np.asarray(POINTS[7]); t=800_000_000
        self.step(8,p,gps(8,R@(p+np.array((.3,0,0)))+T,stamp=t),reliability=.1)
        low=np.linalg.norm(self.engine.position_correction-prior)
        self.assertGreater(low,0.); self.assertLess(low,.01)
        self.assertEqual(self.engine.aligner.alignment.count,6)

    def test_excessive_innovation_is_rejected(self):
        for i,p in enumerate(POINTS[:6],1):
            t=i*100_000_000; p=np.asarray(p,dtype=float)
            self.step(i,p,gps(i,R@p+T,stamp=t),continuous=i>1)
        before=self.engine.position_correction.copy(); p=np.asarray(POINTS[6]); t=700_000_000
        result=self.step(7,p,gps(7,R@p+T+np.array((10.,0,0)),stamp=t))
        np.testing.assert_allclose(self.engine.position_correction,before)
        self.assertIn('gps_correction_innovation_rejected',result.reasons)

    def test_frame_change_reports_discarded_correction_and_breaks_continuity(self):
        for i,p in enumerate(POINTS[:6],1):
            t=i*100_000_000; p=np.asarray(p,dtype=float)
            self.step(i,p,gps(i,R@p+T,stamp=t),continuous=i>1)
        p=np.asarray(POINTS[6],dtype=float)
        corrected=self.step(7,p,gps(7,R@(p+np.array((.3,0,0)))+T,stamp=700_000_000))
        offset=self.engine.position_correction.copy()
        self.assertGreater(np.linalg.norm(offset),.01)
        self.assertTrue(corrected.state.continuity)

        outage=self.step(8,p)
        np.testing.assert_allclose(self.engine.position_correction,offset)
        np.testing.assert_allclose(outage.state.position_m,corrected.state.position_m)
        self.assertTrue(outage.state.continuity)
        self.assertIn('gps_correction_retained',outage.provenance)
        self.assertNotIn('gps_correction_discarded_alignment_invalidated',outage.reasons)

        changed=gps(9,R@p+T,stamp=900_000_000); changed.coordinate_frame='new_gps_frame'
        result=self.step(9,p,changed)
        self.assertIsNone(self.engine.aligner.alignment)
        np.testing.assert_array_equal(self.engine.position_correction,np.zeros(3))
        np.testing.assert_allclose(np.asarray(result.state.position_m)-outage.state.position_m,-offset,atol=1e-12)
        self.assertEqual(result.state.position_frame,'lidar_segment_0')
        self.assertFalse(result.state.continuity)
        self.assertIn('gps_correction_discarded_alignment_invalidated',result.reasons)

        resumed=self.step(10,p)
        self.assertTrue(resumed.state.continuity)
        self.assertNotIn('gps_correction_discarded_alignment_invalidated',resumed.reasons)

    def test_invalidating_zero_correction_keeps_same_segment_continuity(self):
        for i,p in enumerate(POINTS[:6],1):
            p=np.asarray(p,dtype=float)
            self.step(i,p,gps(i,R@p+T,stamp=i*100_000_000),continuous=i>1)
        self.engine.position_correction[:]=0.
        p=np.asarray(POINTS[6],dtype=float)
        reading=gps(7,R@p+T,stamp=700_000_000); reading.coordinate_frame='new_gps_frame'
        result=self.step(7,p,reading)
        self.assertIsNone(self.engine.aligner.alignment)
        self.assertTrue(result.state.continuity)
        self.assertNotIn('gps_correction_discarded_alignment_invalidated',result.reasons)


if __name__=='__main__': unittest.main()
