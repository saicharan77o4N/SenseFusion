import unittest
from dataclasses import replace
from pathlib import Path
import math
import numpy as np

from src.acquisition.imu_sensor import ImuReading
from src.navigation.imu_motion import ImuMotionEstimator, load_extrinsic, so3_exp
from src.navigation.moving_imu_initialization import MovingImuInitializer
from scripts.evaluate_imu_initialization import synthetic_item


class MovingInitializerTests(unittest.TestCase):
    def setUp(self):
        self.ext=load_extrinsic(Path('data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml'))
        self.gravity=np.array((0.,0.,-9.80665)); self.bg=np.array((.012,-.018,.009)); self.ba=np.array((.08,-.05,.04))

    def sequence(self,mode='excited',segment_change=None,missing=None,noise=False,corrupt_gyro=False,bad_stamp=False):
        initializer=MovingImuInitializer(self.ext); pose=np.eye(4); velocity=np.array((.4,-.2,.1)); initial_velocity=None
        output=None; rng=np.random.default_rng(3201)
        for i in range(1,42):
            start=(i-1)*100_000_000; now=i*100_000_000
            if mode=='static': omega=np.zeros(3)
            elif mode=='one_axis': omega=np.array((0.,0.,.6))
            else: omega=np.array((1.1*math.sin(i*.13),1.0*math.cos(i*.11),.8*math.sin(i*.08)+.5))
            acceleration=np.array((.25*math.sin(i*.1),.2*math.cos(i*.12),.1*math.sin(i*.07)))
            readings=[]
            for j in range(1,11):
                mid=pose[:3,:3]@so3_exp(omega*.005)
                force=mid.T@(acceleration-self.gravity)+self.ba
                stamp=start+j*10_000_000
                gyro_noise=rng.normal(0.,.0005,3) if noise else np.zeros(3)
                if corrupt_gyro and i==35: gyro_noise=gyro_noise+np.array((2.,-2.,1.))
                accel_noise=rng.normal(0.,.002,3) if noise else np.zeros(3)
                readings.append(ImuReading(stamp,stamp,tuple(omega+self.bg+gyro_noise),tuple(force+accel_noise)))
                pose[:3,3]+=velocity*.01+.5*acceleration*.01**2
                velocity+=acceleration*.01; pose[:3,:3]=pose[:3,:3]@so3_exp(omega*.01)
            if i==1: initial_velocity=velocity.copy()
            item,odom=synthetic_item(now,start,readings,pose@self.ext.imu_from_lidar,self.ext)
            item.health.sensors[0].measurement_timestamp_ns=now
            if bad_stamp and i==41: item.health.sensors[0].measurement_timestamp_ns=now-1
            if segment_change is not None and i>=segment_change: odom.segment=1
            if i==missing: item.observation.imu_readings=()
            output=initializer.observe(item,odom)
        return initializer,output,initial_velocity,velocity

    def test_excited_known_motion_estimates_bias_gravity_and_velocity(self):
        initializer,report,v0,v1=self.sequence()
        self.assertTrue(report.ready,(report.reasons,report.metrics))
        self.assertEqual(report.metrics['translation_rank'],9)
        np.testing.assert_allclose(report.gyro_bias_rad_s,self.bg,atol=2e-4)
        np.testing.assert_allclose(report.accel_bias_m_s2,self.ba,atol=2e-3)
        np.testing.assert_allclose(report.gravity_local_m_s2,self.gravity,atol=2e-3)
        np.testing.assert_allclose(report.velocity_initial_m_s,v0,atol=2e-3)
        np.testing.assert_allclose(report.velocity_imu_m_s,v1,atol=2e-3)
        estimator=ImuMotionEstimator(); initializer.initialize_estimator(estimator,report)
        np.testing.assert_allclose(estimator.v,v1,atol=2e-3)
        with self.assertRaises(ValueError): initializer.initialize_estimator(estimator,report)

    def test_no_rotation_and_single_axis_are_rejected(self):
        for mode in ('static','one_axis'):
            with self.subTest(mode=mode):
                _,report,_,_=self.sequence(mode)
                self.assertFalse(report.ready); self.assertIsNone(report.gravity_local_m_s2)
                self.assertTrue(set(report.reasons)&{'insufficient_rotation_excitation','translation_unobservable_or_ill_conditioned'})

    def test_small_noise_remains_physically_consistent(self):
        _,report,_,velocity=self.sequence(noise=True)
        self.assertTrue(report.ready,(report.reasons,report.metrics))
        np.testing.assert_allclose(report.gyro_bias_rad_s,self.bg,atol=.001)
        np.testing.assert_allclose(report.accel_bias_m_s2,self.ba,atol=.02)
        np.testing.assert_allclose(report.gravity_local_m_s2,self.gravity,atol=.02)
        np.testing.assert_allclose(report.velocity_imu_m_s,velocity,atol=.01)

    def test_new_segment_and_missing_samples_discard_old_history(self):
        for options in ({'segment_change':38},{'missing':38}):
            with self.subTest(options=options):
                initializer,report,_,_=self.sequence(**options)
                self.assertFalse(report.ready); self.assertIn('insufficient_valid_history',report.reasons)
                with self.assertRaises(ValueError): initializer.initialize_estimator(ImuMotionEstimator(),report)

    def test_inconsistent_accelerometer_is_rejected(self):
        # A mismatched force must fail the physical or residual gates.
        self.gravity=np.array((0.,0.,-4.))
        _,report,_,_=self.sequence()
        self.assertFalse(report.ready); self.assertIn('translation_residual_or_physical_limit',report.reasons)

    def test_inconsistent_gyro_and_health_timestamps_are_rejected(self):
        _,report,_,_=self.sequence(corrupt_gyro=True)
        self.assertFalse(report.ready); self.assertIn('gyro_residual_or_bias_limit',report.reasons)
        _,report,_,_=self.sequence(bad_stamp=True)
        self.assertFalse(report.ready); self.assertIn('incompatible_interval_or_health_timestamp',report.reasons)


if __name__=='__main__': unittest.main()
