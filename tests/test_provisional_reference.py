import math
import unittest
import numpy as np
from scripts.provisional_reference_evaluation import transform, optical_to_base, quaternion, xacro_chain, trajectory_metrics
from src.navigation.imu_motion import load_extrinsic
from scripts.evaluate_measured_reference import measured_chain


class ProvisionalReferenceTests(unittest.TestCase):
    def test_nominal_xacro_chain_and_yaml_directions(self):
        c=xacro_chain(); t=c['base_from_lidar']
        np.testing.assert_allclose(t[:3,3],[-.08425,-.025,.050188],atol=1e-10)
        self.assertAlmostEqual(math.degrees(math.atan2(t[1,0],t[0,0])),135.)
        yaml=load_extrinsic('data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml')
        np.testing.assert_allclose(c['imu_from_lidar'],yaml.imu_from_lidar,atol=1e-9)
        np.testing.assert_allclose(c['lidar_from_imu'],yaml.lidar_from_imu,atol=1e-9)
        np.testing.assert_allclose(c['lidar_from_imu']@c['imu_from_lidar'],np.eye(4),atol=1e-9)

    def test_optical_basis_and_quaternion_sign(self):
        r=optical_to_base()[:3,:3]
        np.testing.assert_array_equal(r@[1,0,0],[0,-1,0])
        np.testing.assert_array_equal(r@[0,1,0],[0,0,-1])
        np.testing.assert_array_equal(r@[0,0,1],[1,0,0])
        np.testing.assert_allclose(quaternion((0,0,1,0)),quaternion((0,0,-1,0)),atol=1e-12)
        self.assertAlmostEqual(np.linalg.det(r),1.)

    def test_alignment_and_relative_errors(self):
        origin=transform((5,3,-2),(0,0,.4))
        est=[np.eye(4),transform((1,0,0),(0,0,.1)),transform((2,0,0),(0,0,.2))]
        refs=[origin@x for x in est]; m=trajectory_metrics(refs,est)
        self.assertLess(m['absolute_translation_rmse_m'],1e-12)
        self.assertLess(m['relative_translation_rmse_m'],1e-12)
        self.assertLess(m['relative_rotation_rmse_rad'],1e-7)
        altered=list(est);altered[-1]=transform((2.3,0,0),(0,0,.3))
        m=trajectory_metrics(refs,altered)
        self.assertGreater(m['absolute_translation_rmse_m'],0.)
        self.assertGreater(m['relative_rotation_rmse_rad'],0.)

    def test_rotating_lever_arm_affects_reference_lidar_position(self):
        body=[np.eye(4),transform((0,0,0),(0,0,math.pi/2))]
        lever=transform((1,0,0))
        lidar=[x@lever for x in body]
        np.testing.assert_allclose(lidar[0][:3,3],[1,0,0],atol=1e-12)
        np.testing.assert_allclose(lidar[1][:3,3],[0,1,0],atol=1e-12)
        self.assertAlmostEqual(np.linalg.norm(lidar[1][:3,3]-lidar[0][:3,3]),math.sqrt(2))

    def test_measured_chain_point_order_noncommuting(self):
        camera_imu=transform((.1,-.2,.3),(.2,-.4,.1))
        imu_lidar=transform((-.05,.03,.07),(-.3,.1,.5))
        p=np.array([1.,2.,3.,1.])
        np.testing.assert_allclose(measured_chain(camera_imu,imu_lidar)@p,camera_imu@(imu_lidar@p),atol=1e-12)
        self.assertFalse(np.allclose(measured_chain(camera_imu,imu_lidar)@p,imu_lidar@(camera_imu@p)))


if __name__=='__main__': unittest.main()
