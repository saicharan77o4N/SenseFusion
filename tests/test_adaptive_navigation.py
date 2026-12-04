import unittest
from types import SimpleNamespace as N
import numpy as np
from src.sensor_health import Eligibility
from src.navigation.adaptive_navigation import AdaptiveNavigationEngine, AdaptiveNavigationPipeline, NavigationMode
from src.acquisition.imu_sensor import ImuReading
from src.navigation.imu_motion import ImuMotionEstimator, MotionStatus, LidarImuExtrinsic, so3_exp
from src.navigation.lidar_odometry import OdometryStatus
from tests.test_navigation_health import ORIGIN


def health(modality,now,stamp,eligible=True):
    return N(modality=modality,decision_timestamp_ns=now,measurement_timestamp_ns=stamp,reliability=N(eligibility=Eligibility.ELIGIBLE if eligible else Eligibility.INELIGIBLE,effective_score=1. if eligible else 0.))


class StubImu:
    def __init__(self): self.status=MotionStatus.UNAVAILABLE; self.anchors=[]
    def consume(self,item):
        return N(state=N(status=self.status,rotation_world_from_imu=((1.,0.,0.),(0.,1.,0.),(0.,0.,1.)) if self.status in (MotionStatus.ORIENTATION_ONLY,MotionStatus.TRANSLATION) else None,coordinate_frame='lidar_segment_0',orientation_uncertainty=.1,position_uncertainty=.2 if self.status==MotionStatus.TRANSLATION else None,position_m=(1.,0.,0.) if self.status==MotionStatus.TRANSLATION else None,velocity_m_s=(0.,0.,0.) if self.status==MotionStatus.TRANSLATION else None))
    def anchor_lidar(self,*args): self.anchors.append(args)


class StubOdometry:
    def __init__(self): self.status=OdometryStatus.INITIALIZED; self.segment=0
    def process(self,item):
        return N(status=self.status,timestamp_ns=item.observation.timestamp_ns,local_pose=np.eye(4) if self.status!=OdometryStatus.REJECTED else None,segment=self.segment,continuity=self.status==OdometryStatus.ACCEPTED)


class ControlledOdometry:
    """Controlled accepted/rejected results around the real IMU estimator."""
    def __init__(self): self.result=None
    def process(self,item): return self.result


def rigid_pose(rotation,position,extrinsic):
    imu_pose=np.eye(4); imu_pose[:3,:3]=rotation; imu_pose[:3,3]=position
    return imu_pose@extrinsic.imu_from_lidar


def odometry_result(now,*,status=OdometryStatus.ACCEPTED,segment=0,pose=None,continuity=True):
    return N(status=status,timestamp_ns=now,local_pose=pose if status!=OdometryStatus.REJECTED else None,
             segment=segment if status!=OdometryStatus.REJECTED else None,continuity=continuity,
             frame='os1_lidar',registration=N(inlier_rmse_m=.01))


def actual_imu_item(relative_now_ns,relative_previous_ns,relative_sample_ns,*,gyro=(0.,0.,0.),acc=(0.,0.,9.81),available=True):
    now=ORIGIN+relative_now_ns; sample=ImuReading(ORIGIN+relative_sample_ns,relative_sample_ns,gyro,acc)
    reliability=N(eligibility=Eligibility.ELIGIBLE,effective_score=1.)
    sensors=tuple(N(modality=modality,decision_timestamp_ns=now,measurement_timestamp_ns=now,
                    sensor_id='ouster_imu' if modality=='imu' else modality,reliability=reliability)
                  for modality in ('gps','lidar','imu'))
    observation=N(timestamp_ns=now,relative_timestamp_ns=relative_now_ns,
                  previous_scan_timestamp_ns=ORIGIN+relative_previous_ns if available else None,
                  imu_availability='available' if available else 'unavailable',
                  imu_readings=(sample,) if available else (),gps=None)
    return N(observation=observation,health=N(timestamp_ns=now,sensors=sensors))


class AdaptiveTests(unittest.TestCase):
    def setUp(self):
        self.imu=StubImu(); self.lidar=StubOdometry(); self.engine=AdaptiveNavigationEngine(odometry=self.lidar,imu=self.imu,extrinsic=LidarImuExtrinsic(np.eye(4),np.eye(4),'test'))
    def item(self,t,*,gps=False,lidar=True,imu=True,stamp=None):
        stamp=t if stamp is None else stamp
        reading=N(measurement_id='g'+str(stamp),timestamp_ns=stamp,position_m=(1.,2.,3.),coordinate_frame='gps_world',horizontal_std_m=1.,vertical_std_m=2.)
        selection=N(reading=reading,age_ns=t-stamp,state='new' if stamp==t else 'previous') if gps else None
        return N(observation=N(timestamp_ns=t,gps=selection),health=N(timestamp_ns=t,sensors=(health('gps',t,stamp,gps),health('lidar',t,t,lidar),health('imu',t,t,imu))))
    def test_separate_frames_and_segments(self):
        a=self.engine.process(self.item(1,gps=True));self.assertEqual(a.mode,NavigationMode.LIDAR_ONLY)
        self.assertEqual(a.state.position_frame,'lidar_segment_0');self.assertEqual(a.gps_observation.coordinate_frame,'gps_world')
        self.assertIn('gps_and_local_frames_not_aligned',a.reasons);self.assertFalse(a.state.continuity)
        self.lidar.status=OdometryStatus.ACCEPTED
        self.assertTrue(self.engine.process(self.item(2)).state.continuity)
        self.lidar.segment=1;self.assertFalse(self.engine.process(self.item(3)).state.continuity)
    def test_failures_and_repeated_gps(self):
        self.lidar.status=OdometryStatus.REJECTED
        a=self.engine.process(self.item(10,gps=True,lidar=False,imu=False));self.assertEqual(a.mode,NavigationMode.GPS_ONLY);self.assertTrue(a.gps_is_distinct)
        b=self.engine.process(self.item(11,gps=True,lidar=False,imu=False,stamp=10));self.assertFalse(b.gps_is_distinct);self.assertEqual(b.state.position_timestamp_ns,10)
        self.imu.status=MotionStatus.ORIENTATION_ONLY
        c=self.engine.process(self.item(12,gps=True,lidar=False,stamp=10));self.assertEqual(c.mode,NavigationMode.GPS_PARTIAL)
        d=self.engine.process(self.item(13,lidar=False,imu=False));self.assertEqual(d.mode,NavigationMode.UNAVAILABLE);self.assertIsNone(d.state.position_m)
    def test_uncertainty_and_expiry(self):
        self.lidar.status=OdometryStatus.REJECTED; self.imu.status=MotionStatus.ORIENTATION_ONLY
        self.engine.config['max_orientation_uncertainty_rad']=.01
        d=self.engine.process(self.item(1,lidar=False));self.assertEqual(d.mode,NavigationMode.UNAVAILABLE)
        self.imu.status=MotionStatus.EXPIRED
        d=self.engine.process(self.item(2,lidar=False));self.assertIsNone(d.state.orientation)
    def test_recovery_with_zero_reliability_is_not_used(self):
        self.lidar.status=OdometryStatus.REJECTED
        item=self.item(1,gps=True,lidar=False,imu=False)
        item.health.sensors[0].reliability.effective_score=0.
        self.assertEqual(self.engine.process(item).mode,NavigationMode.UNAVAILABLE)
        result=self.engine.process(self.item(2,gps=True,lidar=False,imu=False))
        self.assertEqual(result.mode,NavigationMode.GPS_ONLY)
    def test_pipeline_closes_wrapped_source(self):
        class Source:
            closed=False
            def read(self): return None
            def close(self): self.closed=True
        source=Source()
        with AdaptiveNavigationPipeline(source,self.engine) as pipeline:
            self.assertIsNone(pipeline.read())
        self.assertTrue(source.closed)

    def test_uncertainty_accumulates_and_anchor_carries_into_fallback(self):
        first=self.engine.process(self.item(1_000_000_000))
        self.lidar.status=OdometryStatus.ACCEPTED
        second=self.engine.process(self.item(2_000_000_000))
        self.assertGreater(second.state.position_uncertainty_m,first.state.position_uncertainty_m)
        self.assertGreater(second.state.orientation_uncertainty_rad,first.state.orientation_uncertainty_rad)
        self.lidar.status=OdometryStatus.REJECTED;self.imu.status=MotionStatus.TRANSLATION
        third=self.engine.process(self.item(3_000_000_000,lidar=False))
        self.assertAlmostEqual(third.state.position_uncertainty_m,second.state.position_uncertainty_m+.2)
        self.assertTrue(third.state.continuity)
        fourth=self.engine.process(self.item(4_000_000_000,lidar=False))
        self.assertTrue(fourth.state.continuity);self.assertEqual(fourth.active_sources,('imu',))
        self.imu.status=MotionStatus.EXPIRED
        self.engine.process(self.item(5_000_000_000,lidar=False))
        self.imu.status=MotionStatus.TRANSLATION
        self.assertFalse(self.engine.process(self.item(6_000_000_000,lidar=False)).state.continuity)

    def test_gps_alternative_and_final_sources_after_uncertainty_gate(self):
        self.engine.config['max_position_uncertainty_m']=2.1
        self.engine.process(self.item(1_000_000_000))
        self.lidar.status=OdometryStatus.ACCEPTED
        self.engine.config['lidar_position_growth_m_s']=3.
        result=self.engine.process(self.item(2_000_000_000,gps=True))
        self.assertEqual(result.state.position_frame,'gps_world')
        self.assertEqual(result.mode,NavigationMode.GPS_PARTIAL)
        self.assertEqual(set(result.active_sources),{'gps','lidar'})
        self.engine.config['max_orientation_uncertainty_rad']=.001
        result=self.engine.process(self.item(3_000_000_000,gps=True))
        self.assertEqual(result.mode,NavigationMode.GPS_ONLY)
        self.assertEqual(result.active_sources,('gps',))

    def test_new_segment_resets_local_uncertainty_and_continuity(self):
        self.engine.process(self.item(1_000_000_000));self.lidar.status=OdometryStatus.ACCEPTED
        old=self.engine.process(self.item(2_000_000_000))
        self.lidar.segment=1
        new=self.engine.process(self.item(3_000_000_000))
        self.assertFalse(new.state.continuity)
        self.assertLess(new.state.position_uncertainty_m,old.state.position_uncertainty_m)

    def test_imu_alternative_after_lidar_orientation_rejection(self):
        self.engine.process(self.item(1_000_000_000));self.lidar.status=OdometryStatus.ACCEPTED
        self.imu.status=MotionStatus.ORIENTATION_ONLY
        self.engine.config['lidar_orientation_growth_rad_s']=1.
        self.engine.config['max_orientation_uncertainty_rad']=.3
        result=self.engine.process(self.item(2_000_000_000))
        self.assertEqual(result.state.orientation_kind,'predicted')
        self.assertEqual(set(result.active_sources),{'lidar','imu'})
        self.assertEqual(result.mode,NavigationMode.LIDAR_IMU)

    def test_old_segment_imu_alternative_rejected_on_new_segment(self):
        self.engine.process(self.item(1_000_000_000))
        self.lidar.segment=1; self.lidar.status=OdometryStatus.ACCEPTED
        self.imu.status=MotionStatus.TRANSLATION
        self.engine.config['lidar_position_anchor_m']=10.
        result=self.engine.process(self.item(2_000_000_000))
        self.assertIsNone(result.state.position_m)
        self.assertNotEqual(result.state.position_frame,'lidar_segment_0')

    def test_registration_residual_uses_separate_units(self):
        self.engine.process(self.item(1_000_000_000)); self.lidar.status=OdometryStatus.ACCEPTED
        self.engine.config['lidar_position_registration_rmse_factor']=2.
        self.engine.config['lidar_orientation_registration_rmse_rad_per_m']=1.
        result=self.engine.process(self.item(2_000_000_000))
        self.assertAlmostEqual(result.state.position_uncertainty_m,.15+.02+2*.15)
        self.assertAlmostEqual(result.state.orientation_uncertainty_rad,.05+.01+.15)


class ActualImuAdaptiveIntegrationTests(unittest.TestCase):
    def setUp(self):
        rotation=so3_exp((.2,-.1,.3)); imu_from_lidar=np.eye(4)
        imu_from_lidar[:3,:3]=rotation; imu_from_lidar[:3,3]=(.4,-.2,.1)
        self.extrinsic=LidarImuExtrinsic(imu_from_lidar,np.linalg.inv(imu_from_lidar),'synthetic_nonzero_lever_arm')
        self.odometry=ControlledOdometry(); self.imu=ImuMotionEstimator()
        self.engine=AdaptiveNavigationEngine(odometry=self.odometry,imu=self.imu,extrinsic=self.extrinsic)

    def bootstrap(self,*,position=(0.,0.,0.),velocity=(1.,0.,0.),acceleration=(0.,0.,0.),omega=(0.,0.,1.)):
        self.position=np.asarray(position,dtype=float); self.velocity=np.asarray(velocity,dtype=float)
        self.acceleration=np.asarray(acceleration,dtype=float); self.omega=np.asarray(omega,dtype=float)
        self.gravity=np.array((0.,0.,-9.81)); self.imu.initialize(ORIGIN,rotation_world_from_imu=np.eye(3),
            position_m=self.position,velocity_m_s=self.velocity,gravity_world_m_s2=self.gravity,coordinate_frame='lidar_segment_0')
        return self.at(10_000_000,lidar=True)

    def expected_imu(self,relative_ns):
        elapsed=relative_ns/1e9; rotation=so3_exp(self.omega*elapsed)
        position=self.position+self.velocity*elapsed+.5*self.acceleration*elapsed**2
        velocity=self.velocity+self.acceleration*elapsed
        return rotation,position,velocity

    def at(self,relative_now_ns,*,lidar=False,segment=0,status=OdometryStatus.ACCEPTED,available=True):
        now=ORIGIN+relative_now_ns; previous=relative_now_ns-10_000_000; sample=relative_now_ns-5_000_000
        rotation,position,_=self.expected_imu(relative_now_ns)
        if lidar:
            self.odometry.result=odometry_result(now,status=status,segment=segment,
                pose=rigid_pose(rotation,position,self.extrinsic),continuity=status==OdometryStatus.ACCEPTED)
        else:
            self.odometry.result=odometry_result(now,status=OdometryStatus.REJECTED,continuity=False)
        sample_rotation,_,_=self.expected_imu(sample)
        specific_force=sample_rotation.T@(self.acceleration-self.gravity)+self.imu.accel_bias
        gyro=self.omega+self.imu.gyro_bias
        return self.engine.process(actual_imu_item(relative_now_ns,previous,sample,gyro=tuple(gyro),acc=tuple(specific_force),available=available))

    def test_asynchronous_lidar_anchor_uses_actual_held_sample(self):
        decision=self.bootstrap(position=(1.,2.,3.),velocity=(2.,-1.,.5))
        rotation,position,velocity=self.expected_imu(10_000_000)
        self.assertEqual(decision.mode,NavigationMode.LIDAR_ONLY)
        self.assertEqual(self.imu.time,ORIGIN+10_000_000)
        np.testing.assert_allclose(self.imu.p,position,atol=1e-12)
        np.testing.assert_allclose(self.imu.v,velocity,atol=1e-12)
        self.assertEqual(self.imu.anchor_time,ORIGIN+10_000_000)
        self.assertEqual(self.imu._last_lidar_anchor,ORIGIN+10_000_000)

    def test_compatible_reanchor_preserves_initialized_state_without_double_integration(self):
        self.imu.gyro_bias=np.array((.01,-.02,.03)); self.imu.accel_bias=np.array((.1,-.2,.05))
        self.bootstrap(velocity=(.7,-.4,.2),acceleration=(.3,-.1,.05),omega=(0.,0.,.4))
        self.at(20_000_000,lidar=True)
        _,position,velocity=self.expected_imu(20_000_000)
        np.testing.assert_allclose(self.imu.p,position,atol=1e-12)
        np.testing.assert_allclose(self.imu.v,velocity,atol=1e-12)
        np.testing.assert_allclose(self.imu.gravity,self.gravity,atol=1e-12)
        np.testing.assert_allclose(self.imu.gyro_bias,(.01,-.02,.03),atol=1e-12)
        np.testing.assert_allclose(self.imu.accel_bias,(.1,-.2,.05),atol=1e-12)

    def test_lidar_origin_pose_orientation_and_velocity_follow_rotating_lever_arm(self):
        self.bootstrap(position=(1.,-2.,.5),velocity=(.3,.4,-.1),omega=(0.,0.,2.))
        decision=self.at(20_000_000,lidar=False)
        rotation,position,velocity=self.expected_imu(20_000_000)
        expected=rigid_pose(rotation,position,self.extrinsic)
        expected_velocity=velocity+rotation@np.cross(self.omega,self.extrinsic.imu_from_lidar[:3,3])
        np.testing.assert_allclose(decision.state.position_m,expected[:3,3],atol=1e-12)
        np.testing.assert_allclose(decision.state.orientation,expected[:3,:3],atol=1e-12)
        np.testing.assert_allclose(decision.state.velocity_m_s,expected_velocity,atol=1e-12)
        self.assertEqual((decision.state.position_frame,decision.state.position_kind),('lidar_segment_0','predicted'))

    def test_consecutive_initialized_translation_predictions_are_continuous_until_horizon(self):
        self.bootstrap(velocity=(1.,0.,0.),acceleration=(.2,0.,0.))
        predictions=[self.at(relative,lidar=False) for relative in (20_000_000,30_000_000,40_000_000)]
        self.assertTrue(all(row.state.continuity for row in predictions))
        self.assertTrue(all(row.mode==NavigationMode.IMU_ONLY for row in predictions))
        self.assertTrue(all(row.state.position_kind=='predicted' for row in predictions))
        positions=[row.state.position_m[0] for row in predictions]
        uncertainties=[row.state.position_uncertainty_m for row in predictions]
        self.assertLess(positions[0],positions[1]); self.assertLess(positions[1],positions[2])
        self.assertLess(uncertainties[0],uncertainties[1]); self.assertLess(uncertainties[1],uncertainties[2])

    def test_new_segments_missing_samples_and_expiry_do_not_keep_translation(self):
        with self.subTest('independent_segment'):
            self.bootstrap(); self.at(20_000_000,lidar=True,segment=1,status=OdometryStatus.INITIALIZED)
            decision=self.at(30_000_000,lidar=False)
            self.assertIsNone(decision.state.position_m); self.assertIsNone(decision.state.velocity_m_s)
            self.assertFalse(decision.state.continuity)
        with self.subTest('missing_imu'):
            self.setUp(); self.bootstrap(); decision=self.at(20_000_000,lidar=False,available=False)
            self.assertIsNone(decision.state.position_m); self.assertFalse(decision.state.continuity)
        with self.subTest('expired_prediction'):
            self.setUp(); self.bootstrap()
            for relative in range(30_000_000,520_000_000,20_000_000): self.at(relative,lidar=False)
            decision=self.at(530_000_000,lidar=False)
            self.assertIsNone(decision.state.position_m); self.assertFalse(decision.state.continuity)

if __name__=='__main__':unittest.main()
