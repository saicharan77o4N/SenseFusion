import math
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import numpy as np

from src.navigation.health import NavigationHealthMonitor, MonitoredNavigationObservation
from src.navigation.imu_motion import (ImuMotionEstimator, MotionStatus, so3_exp, load_extrinsic,
    lidar_pose_to_imu, lidar_velocity_from_imu)
from src.navigation.lidar_odometry import OdometryStatus
from tests.test_navigation_health import make, ORIGIN


def item(t,monitor,*,acc=(0.,0.,9.81),gyro=(0.,0.,0.)):
    obs=make(t); sample=replace(obs.imu_readings[0],acceleration_m_s2=acc,angular_velocity_rad_s=gyro)
    obs=replace(obs,imu_readings=(sample,))
    return MonitoredNavigationObservation(obs,monitor.assess(obs))


class ImuMotionTests(unittest.TestCase):
    def setUp(self): self.monitor=NavigationHealthMonitor(); self.engine=ImuMotionEstimator()
    def initialize(self,**kw): self.engine.initialize(ORIGIN,rotation_world_from_imu=np.eye(3),position_m=(0,0,0),velocity_m_s=(0,0,0),gravity_world_m_s2=(0,0,-9.81),**kw)

    def test_stationary_specific_force_and_constant_acceleration(self):
        self.initialize()
        for i in range(1,11): result=self.engine.consume(item(i*.01,self.monitor))
        np.testing.assert_allclose(result.state.position_m,(0,0,0),atol=1e-10)
        for i in range(11,21): result=self.engine.consume(item(i*.01,self.monitor,acc=(1,0,9.81)))
        self.assertAlmostEqual(result.state.velocity_m_s[0],.1,places=7)
        self.assertAlmostEqual(result.state.position_m[0],.005,places=7)

    def test_constant_rotation_and_nanosecond_precision(self):
        self.engine.initialize(ORIGIN)
        for i in range(1,11): result=self.engine.consume(item(i*.01,self.monitor,gyro=(0,0,1.)))
        np.testing.assert_allclose(result.state.rotation_world_from_imu,so3_exp((0,0,.1)),atol=1e-10)
        self.assertEqual(result.source_timestamp_ns,ORIGIN+100_000_000)
        self.assertIsNone(result.state.position_m)

    def test_rotated_sensor_specific_force(self):
        r=so3_exp((0,math.pi/2,0))
        self.engine.initialize(ORIGIN,rotation_world_from_imu=r,position_m=(0,0,0),velocity_m_s=(0,0,0),gravity_world_m_s2=(0,0,-9.81))
        force=tuple(r.T@np.array([1.,0.,9.81]))
        for i in range(1,11): result=self.engine.consume(item(i*.01,self.monitor,acc=force))
        np.testing.assert_allclose(result.state.position_m,(.005,0,0),atol=1e-9)

    def test_duplicate_poll_not_integrated_and_gap_abstains(self):
        self.initialize(); sample=item(.01,self.monitor,acc=(1,0,9.81))
        first=self.engine.consume(sample); repeated=self.engine.consume(sample)
        self.assertEqual(first.state.position_m,repeated.state.position_m)
        broken=item(.1,self.monitor)
        result=self.engine.consume(broken)
        self.assertEqual(result.state.status,MotionStatus.UNAVAILABLE)
        self.assertIsNone(result.state.position_m)

    def test_same_decision_failure_excludes_previous_state(self):
        self.initialize(); sample=item(.01,self.monitor)
        self.assertEqual(self.engine.consume(sample).state.status,MotionStatus.TRANSLATION)
        failed=replace(sample.observation,imu_readings=(),imu_availability='unavailable')
        result=self.engine.consume(MonitoredNavigationObservation(failed,self.monitor.assess(failed)))
        self.assertEqual(result.state.status,MotionStatus.UNAVAILABLE)
        self.assertIsNone(result.state.rotation_world_from_imu)

    def test_first_batch_large_gap_is_rejected(self):
        obs=make(.1); obs=replace(obs,previous_scan_timestamp_ns=ORIGIN)
        report=self.monitor.assess(obs)
        result=self.engine.consume(MonitoredNavigationObservation(obs,report))
        self.assertEqual(result.state.status,MotionStatus.UNAVAILABLE)

    def test_bias_drift_uncertainty_and_horizon(self):
        self.initialize(); widths=[]
        for i in range(1,11):
            r=self.engine.consume(item(i*.01,self.monitor,acc=(.2,0,9.81))); widths.append(r.state.position_uncertainty)
        self.assertGreater(r.state.position_m[0],0.)
        self.assertGreater(widths[-1],widths[0])
        expired=self.engine.predict(ORIGIN+600_000_000)
        self.assertEqual(expired.state.status,MotionStatus.EXPIRED)
        self.assertIsNone(expired.state.rotation_world_from_imu)

    def test_extrinsic_and_lever_arm(self):
        ext=load_extrinsic(Path('data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml'))
        np.testing.assert_allclose(ext.imu_from_lidar@ext.lidar_from_imu,np.eye(4),atol=1e-7)
        np.testing.assert_allclose(lidar_pose_to_imu(np.eye(4),ext),ext.lidar_from_imu)
        expected=np.cross((0,0,2),ext.imu_from_lidar[:3,3])
        np.testing.assert_allclose(lidar_velocity_from_imu((0,0,0),np.eye(3),(0,0,2),ext),expected)

    def test_extrinsic_origins_and_rotated_pose(self):
        ext=load_extrinsic(Path('data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml'))
        np.testing.assert_allclose(ext.imu_from_lidar@np.array([0,0,0,1]),[-.006253,.011775,.028535,1],atol=1e-9)
        np.testing.assert_allclose(ext.lidar_from_imu@np.array([0,0,0,1]),[-.006253,.011775,-.028535,1],atol=1e-9)
        np.testing.assert_allclose(ext.imu_from_lidar@np.array([1,2,3,1]),[-1.006253,-1.988225,3.028535,1],atol=1e-9)
        pose=np.eye(4); pose[:3,:3]=so3_exp((.3,.2,-.4)); pose[:3,3]=[1,2,3]
        actual=lidar_pose_to_imu(pose,ext)
        np.testing.assert_allclose(actual[:3,3],pose[:3,3]+pose[:3,:3]@[-.006253,.011775,-.028535],atol=1e-9)
        np.testing.assert_allclose(actual[:3,:3],pose[:3,:3]@np.diag([-1,-1,1]),atol=1e-9)
        omega=np.array([.4,-.3,.7]); velocity=np.array([1.,2.,3.])
        np.testing.assert_allclose(lidar_velocity_from_imu(velocity,actual[:3,:3],omega,ext),velocity+actual[:3,:3]@np.cross(omega,[-.006253,.011775,.028535]),atol=1e-9)

    def test_unaligned_initialization_cannot_enable_translation(self):
        with self.assertRaises(ValueError): self.engine.initialize(ORIGIN,position_m=(0,0,0),velocity_m_s=(0,0,0),gravity_world_m_s2=(0,0,-9.81))
        result=self.engine.consume(item(.01,self.monitor))
        self.assertEqual(result.state.status,MotionStatus.ORIENTATION_ONLY)
        self.assertEqual(result.state.coordinate_frame,'relative_imu_initial')
        self.assertIsNone(result.state.position_m)

    def test_out_of_order_and_unavailable_reject(self):
        self.engine.consume(item(.01,self.monitor))
        with self.assertRaises(ValueError): self.engine.consume(item(.005,NavigationHealthMonitor()))
        obs=make(.02); obs=replace(obs,imu_readings=(),imu_availability='unavailable')
        result=self.engine.consume(MonitoredNavigationObservation(obs,self.monitor.assess(obs)))
        self.assertEqual(result.state.status,MotionStatus.UNAVAILABLE)
        self.engine.consume(item(.03,self.monitor))
        subsequent=self.engine.consume(item(.04,self.monitor))
        self.assertEqual(subsequent.state.status,MotionStatus.UNAVAILABLE)
        self.assertIn('explicit_reinitialization_required',subsequent.state.reasons)

    def test_lidar_anchor_must_be_accepted_causal_and_calibrated_frame(self):
        ext=load_extrinsic(Path('data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml'))
        odom=SimpleNamespace(status=OdometryStatus.ACCEPTED,continuity=True,local_pose=np.eye(4),frame='os1_lidar',timestamp_ns=ORIGIN,segment=0)
        with self.assertRaises(ValueError): self.engine.anchor_lidar(odom,ext,ORIGIN-1)
        with self.assertRaises(ValueError): self.engine.anchor_lidar(replace_dummy(odom,status=OdometryStatus.INITIALIZED),ext,ORIGIN)
        with self.assertRaises(ValueError): self.engine.anchor_lidar(replace_dummy(odom,frame='unverified'),ext,ORIGIN)
        self.engine.anchor_lidar(odom,ext,ORIGIN)
        with self.assertRaises(ValueError): self.engine.anchor_lidar(odom,ext,ORIGIN)
        result=self.engine.consume(item(.01,self.monitor))
        self.assertEqual(result.state.status,MotionStatus.ORIENTATION_ONLY)
        self.assertEqual(result.state.coordinate_frame,'lidar_segment_0')
        self.assertIsNone(result.state.position_m)

    def test_explicit_lidar_translation_anchor_uses_lever_arm(self):
        ext=load_extrinsic(Path('data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml'))
        pose=np.eye(4); pose[:3,3]=[1,2,3]
        odom=SimpleNamespace(status=OdometryStatus.ACCEPTED,continuity=True,local_pose=pose,frame='os1_lidar',timestamp_ns=ORIGIN,segment=0)
        self.engine.anchor_lidar(odom,ext,ORIGIN,velocity_m_s=(0,0,0),gravity_world_m_s2=(0,0,-9.81))
        result=self.engine.consume(item(.01,self.monitor))
        self.assertEqual(result.state.status,MotionStatus.TRANSLATION)
        self.assertIsNotNone(result.state.position_m)
        self.assertFalse(np.allclose(lidar_pose_to_imu(pose,ext)[:3,3],pose[:3,3]))

    def test_compatible_anchor_preserves_translation_but_segment_change_does_not(self):
        ext=load_extrinsic(Path('data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml'))
        self.engine.initialize(ORIGIN,rotation_world_from_imu=np.eye(3),position_m=(0,0,0),velocity_m_s=(1,2,3),gravity_world_m_s2=(0,0,-9.81),coordinate_frame='lidar_segment_0')
        odom=SimpleNamespace(status=OdometryStatus.ACCEPTED,continuity=True,local_pose=np.eye(4),frame='os1_lidar',timestamp_ns=ORIGIN,segment=0)
        self.engine.anchor_lidar(odom,ext,ORIGIN)
        np.testing.assert_allclose(self.engine.v,(1,2,3)); np.testing.assert_allclose(self.engine.gravity,(0,0,-9.81))
        self.engine.anchor_lidar(replace_dummy(odom,timestamp_ns=ORIGIN+1,segment=1),ext,ORIGIN+1)
        self.assertIsNone(self.engine.v); self.assertIsNone(self.engine.gravity)

    def test_uncertainty_limit_abstains(self):
        self.initialize(); self.engine.config['max_uncertainty']=.001
        result=self.engine.consume(item(.01,self.monitor))
        self.assertEqual(result.state.status,MotionStatus.EXPIRED)
        self.assertIsNone(result.state.position_m)


def replace_dummy(value,**changes): return SimpleNamespace(**{**vars(value),**changes})


if __name__=='__main__': unittest.main()
