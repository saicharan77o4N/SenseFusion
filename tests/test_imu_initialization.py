import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np

from src.acquisition.imu_sensor import ImuReading
from src.navigation.imu_initialization import StationaryInitializer, velocity_from_poses
from src.navigation.imu_motion import ImuMotionEstimator, load_extrinsic, lidar_pose_to_imu, so3_exp
from tests.test_imu_motion import item as imu_item
from tests.test_navigation_health import ORIGIN
from src.navigation.health import NavigationHealthMonitor
from scripts.evaluate_imu_initialization import synthetic_item, synthetic


class InitializationTests(unittest.TestCase):
    def setUp(self):
        self.ext=load_extrinsic(Path('data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml'))

    def stationary_sequence(self,*,overrides=None,gyro=(.005,-.003,.002),moving=False,poor=False,jitter=False):
        initializer=StationaryInitializer(self.ext,overrides=overrides)
        result=None
        for i in range(1,12):
            t=i*100_000_000; prev=t-100_000_000
            readings=[ImuReading(s,s,gyro,(.02,-.01,9.83665),'ouster_imu') for s in range(prev+10_000_000,t+1,10_000_000)]
            pose=self.ext.imu_from_lidar.copy()
            if moving: pose[0,3]+=i*.1
            if jitter: pose[0,3]+=.05*(-1)**i
            item,odom=synthetic_item(t,prev,readings,pose,self.ext)
            if poor: odom.registration.inlier_rmse_m=.5
            result=initializer.observe(item,odom)
        return initializer,result

    def test_stationary_known_bias_initializes_and_predicts(self):
        data=synthetic(self.ext)
        self.assertTrue(data['initialization']['ready'])
        self.assertEqual(len(data['outage_predictions']),5)
        self.assertLess(data['outage_predictions'][-1]['imu_position_error_m'],.001)
        self.assertGreater(data['outage_predictions'][-1]['constant_velocity_error_m'],.1)
        self.assertGreater(data['outage_predictions'][-1]['position_uncertainty_m'],data['outage_predictions'][0]['position_uncertainty_m'])

    def test_missing_accelerometer_bias_abstains_without_fabricating_gravity(self):
        initializer,result=self.stationary_sequence()
        self.assertFalse(result.ready); self.assertIn('accelerometer_bias_not_supplied',result.reasons)
        self.assertIsNone(result.gravity_local_m_s2)
        with self.assertRaises(ValueError): initializer.initialize_estimator(ImuMotionEstimator(),result)

    def test_motion_and_poor_registration_are_rejected(self):
        opts={'accelerometer_bias_m_s2':[.02,-.01,.03],'accelerometer_bias_provenance':'known synthetic'}
        _,moving=self.stationary_sequence(overrides=opts,moving=True)
        self.assertFalse(moving.ready); self.assertIn('lidar_motion_not_stationary',moving.reasons)
        _,poor=self.stationary_sequence(overrides=opts,poor=True)
        self.assertFalse(poor.ready); self.assertIn('imu_or_lidar_unavailable_or_unreliable',poor.reasons)
        _,jitter=self.stationary_sequence(overrides=opts,jitter=True)
        self.assertIn('lidar_velocity_inconsistent',jitter.reasons); self.assertIsNone(jitter.velocity_imu_m_s)

    def test_gyro_and_bias_prior_gates(self):
        opts={'accelerometer_bias_m_s2':[.02,-.01,.03],'accelerometer_bias_provenance':'known synthetic'}
        _,moving=self.stationary_sequence(overrides=opts,gyro=(.04,0,0))
        self.assertFalse(moving.ready); self.assertIsNone(moving.gyro_bias_rad_s)
        self.assertIn('gyro_mean_not_stationary',moving.reasons)
        with self.assertRaises(ValueError): StationaryInitializer(self.ext,overrides={'accelerometer_bias_m_s2':[0,0,0]})

    def test_only_latest_validated_report_can_initialize(self):
        opts={'accelerometer_bias_m_s2':[.02,-.01,.03],'accelerometer_bias_provenance':'known synthetic'}
        initializer,report=self.stationary_sequence(overrides=opts)
        self.assertTrue(report.ready)
        with self.assertRaises(ValueError): initializer.initialize_estimator(ImuMotionEstimator(),replace(report))
        estimator=ImuMotionEstimator(); initializer.initialize_estimator(estimator,report)
        with self.assertRaises(ValueError): initializer.initialize_estimator(estimator,report)

    def test_velocity_uses_integer_time_and_rejects_bad_order(self):
        base=1_500_000_000_000_000_000
        times=[base,base+100_000_000,base+200_000_000]
        v,spread=velocity_from_poses([(t,(i*.1,0,0)) for i,t in enumerate(times)])
        np.testing.assert_allclose(v,(1,0,0)); self.assertLess(spread,1e-12)
        with self.assertRaises(ValueError): velocity_from_poses([(times[0],(0,0,0)),(times[0],(0,0,0)),(times[-1],(0,0,0))])

    def test_lever_arm_removes_spurious_lidar_origin_motion(self):
        poses=[]; lidar_positions=[]
        for i in range(4):
            imu=np.eye(4); imu[:3,:3]=so3_exp((0,0,i*.1))
            lidar=imu@self.ext.imu_from_lidar
            lidar_positions.append(lidar[:3,3].copy())
            poses.append((i*100_000_000,lidar_pose_to_imu(lidar,self.ext)[:3,3]))
        v,spread=velocity_from_poses(poses)
        self.assertGreater(np.linalg.norm(lidar_positions[-1]-lidar_positions[0]),.001)
        np.testing.assert_allclose(v,(0,0,0),atol=1e-12)
        self.assertLess(spread,1e-12)

    def test_known_initial_velocity_rotation_acceleration_and_bias(self):
        engine=ImuMotionEstimator(); monitor=NavigationHealthMonitor()
        r0=so3_exp((.1,-.2,.05)); velocity=np.array([.4,-.2,.1]); acceleration=np.array([.5,.1,-.05]); gravity=np.array([0,0,-9.80665])
        gyro=np.array([0,0,.1]); gyro_bias=np.array([.005,-.003,.002]); accel_bias=np.array([.02,-.01,.03])
        engine.gyro_bias=gyro_bias; engine.accel_bias=accel_bias
        engine.initialize(ORIGIN,rotation_world_from_imu=r0,position_m=(0,0,0),velocity_m_s=velocity,gravity_world_m_s2=gravity)
        for i in range(1,21):
            t=i*.01; r=r0@so3_exp(gyro*t); f=r.T@(acceleration-gravity)+accel_bias
            result=engine.consume(imu_item(t,monitor,acc=tuple(f),gyro=tuple(gyro+gyro_bias)))
        expected=velocity*.2+.5*acceleration*.2**2
        np.testing.assert_allclose(result.state.position_m,expected,atol=1e-4)
        np.testing.assert_allclose(result.state.rotation_world_from_imu,r0@so3_exp(gyro*.2),atol=1e-8)

    def test_duplicate_decision_rejected(self):
        initializer=StationaryInitializer(self.ext); t=100_000_000
        samples=[ImuReading(s,s,(0,0,0),(0,0,9.80665),'ouster_imu') for s in range(10_000_000,t+1,10_000_000)]
        item,odom=synthetic_item(t,0,samples,self.ext.imu_from_lidar,self.ext)
        initializer.observe(item,odom)
        with self.assertRaises(ValueError): initializer.observe(item,odom)

    def test_inference_opens_no_files_and_rejects_future_pose(self):
        initializer=StationaryInitializer(self.ext); t=100_000_000
        samples=[ImuReading(s,s,(0,0,0),(0,0,9.80665),'ouster_imu') for s in range(10_000_000,t+1,10_000_000)]
        item,odom=synthetic_item(t,0,samples,self.ext.imu_from_lidar,self.ext)
        odom.timestamp_ns=t+1
        with patch('builtins.open',side_effect=AssertionError('inference must not open evaluation files')):
            report=initializer.observe(item,odom)
        self.assertFalse(report.ready)
        self.assertIn('imu_or_lidar_unavailable_or_unreliable',report.reasons)

    def test_discontinuous_lidar_segment_discards_initialization_window(self):
        opts={'accelerometer_bias_m_s2':[.02,-.01,.03],'accelerometer_bias_provenance':'known synthetic'}
        initializer,report=self.stationary_sequence(overrides=opts)
        self.assertTrue(report.ready)
        t=1_200_000_000; prev=t-100_000_000
        samples=[ImuReading(s,s,(.005,-.003,.002),(.02,-.01,9.83665),'ouster_imu') for s in range(prev+10_000_000,t+1,10_000_000)]
        item,odom=synthetic_item(t,prev,samples,self.ext.imu_from_lidar,self.ext); odom.segment=1
        report=initializer.observe(item,odom)
        self.assertFalse(report.ready)
        self.assertIn('insufficient_distinct_history',report.reasons)


if __name__=='__main__': unittest.main()
