import unittest
from dataclasses import replace
from types import SimpleNamespace as N

import numpy as np

from src.acquisition.imu_sensor import ImuReading
from src.navigation.adaptive_navigation import AdaptiveNavigationEngine
from src.navigation.health import NavigationHealthMonitor, MonitoredNavigationObservation
from src.navigation.imu_icp import gyro_icp_initial_transform
from src.navigation.imu_motion import ImuMotionEstimator, LidarImuExtrinsic, so3_exp
from src.navigation.lidar_odometry import LidarOdometry, OdometryStatus
from tests.test_navigation_health import ORIGIN, make


def make_extrinsic():
    transform=np.eye(4); transform[:3,:3]=so3_exp((.3,-.2,.4)); transform[:3,3]=(.2,-.1,.3)
    return LidarImuExtrinsic(transform,np.linalg.inv(transform),'synthetic')


def make_item(monitor,relative_ns,previous_ns,points,samples,*,available=True,initial=False):
    obs=make(relative_ns/1e9,initializing=initial)
    scan=replace(obs.lidar,coordinate_frame='os1_lidar',xyz=points,point_count=len(points))
    obs=replace(obs,lidar=scan,gps=None,previous_scan_timestamp_ns=None if initial else ORIGIN+previous_ns,
                imu_readings=tuple(samples),imu_availability='initializing' if initial else 'available' if available else 'unavailable')
    return MonitoredNavigationObservation(obs,monitor.assess(obs))


def readings(start, rates):
    return [ImuReading(ORIGIN+start+i*10_000_000,start+i*10_000_000,tuple(rate),(0.,0.,9.81))
            for i,rate in enumerate(rates,1)]


class TrackingOdometry(LidarOdometry):
    def process(self,*args,**kwargs):
        result=super().process(*args,**kwargs); self.last_result=result; return result


class ImuIcpTests(unittest.TestCase):
    def setUp(self):
        self.ext=make_extrinsic(); self.points=np.random.default_rng(26).uniform(-4,4,(2000,3))

    def test_noncommuting_async_rotation_and_direction(self):
        monitor=NavigationHealthMonitor(); rates=[(1.,0,0),(0,2.,0),(0,0,3.)]
        samples=readings(1_000_000_000,rates)
        item=make_item(monitor,1_035_000_000,1_000_000_000,self.points,samples)
        prior=gyro_icp_initial_transform(item,self.ext,(0,0,0),30_000_000)
        r=so3_exp((.01,0,0))@so3_exp((0,.02,0))@so3_exp((0,0,.03))@so3_exp((0,0,.015))
        frame=self.ext.imu_from_lidar[:3,:3]; expected=frame.T@r@frame
        np.testing.assert_allclose(prior[:3,:3],expected,atol=1e-12)
        self.assertGreater(np.linalg.norm(expected-expected.T),.01)
        self.assertGreater(np.linalg.norm(r-so3_exp((0,0,.045))@so3_exp((0,.02,0))@so3_exp((.01,0,0))),.0001)
        np.testing.assert_array_equal(prior[:3,3],np.zeros(3))

    def test_invalid_missing_gapped_and_incompatible_inputs_fall_back(self):
        samples=readings(1_000_000_000,[(0,0,1)]*3)
        item=make_item(NavigationHealthMonitor(),1_035_000_000,1_000_000_000,self.points,samples)
        invalid=replace(samples[1],angular_velocity_rad_s=(float('nan'),0,0))
        for obs in (replace(item.observation,imu_readings=(),imu_availability='unavailable'),
                    replace(item.observation,imu_readings=(samples[0],invalid,samples[2])),
                    replace(item.observation,imu_readings=(samples[2],)),
                    replace(item.observation,previous_scan_timestamp_ns=ORIGIN+900_000_000),
                    replace(item.observation,lidar=replace(item.observation.lidar,coordinate_frame='other'))):
            with self.subTest(obs=obs.imu_availability):
                self.assertIsNone(gyro_icp_initial_transform(replace(item,observation=obs),self.ext,(0,0,0),20_000_000))
        bad_sensors=tuple(replace(s,reliability=replace(s.reliability,effective_score=0.)) if s.modality=='imu' else s for s in item.health.sensors)
        self.assertIsNone(gyro_icp_initial_transform(replace(item,health=replace(item.health,sensors=bad_sensors)),self.ext,(0,0,0),30_000_000))
        invalid_ext=LidarImuExtrinsic(self.ext.imu_from_lidar,np.eye(4),'bad inverse')
        self.assertIsNone(gyro_icp_initial_transform(item,invalid_ext,(0,0,0),30_000_000))

    def test_known_point_cloud_transform_and_default_identity(self):
        engine=LidarOdometry(overrides={'voxel_size_m':.1,'min_points':50,'max_correspondence_m':1.,'max_rmse_m':.5})
        true=np.eye(4); true[:3,:3]=so3_exp((.05,-.04,.07)); true[:3,3]=(.1,-.08,.04)
        target=engine.preprocess(replace(make(1).lidar,xyz=self.points,point_count=len(self.points)))
        source_points=(self.points-true[:3,3])@true[:3,:3]
        source=engine.preprocess(replace(make(1.1).lidar,xyz=source_points,point_count=len(source_points)))
        prior=np.eye(4); prior[:3,:3]=true[:3,:3]
        result=engine.register(source,target,prior,initial_guess_source='imu_rotation')
        self.assertEqual(result.initial_guess_source,'imu_rotation'); self.assertEqual(result.status,'accepted')
        np.testing.assert_allclose(result.source_to_target,true,atol=.025)
        self.assertEqual(engine.register(source,target).initial_guess_source,'identity')
        invalid=np.eye(4); invalid[0,0]=2
        with self.assertRaises(ValueError): engine.register(source,target,invalid)

    def test_adaptive_pipeline_uses_prior_and_missing_imu_uses_identity(self):
        monitor=NavigationHealthMonitor(); odom=TrackingOdometry(overrides={'voxel_size_m':.1,'min_points':50,'max_correspondence_m':1.,'max_rmse_m':.5})
        engine=AdaptiveNavigationEngine(odometry=odom,imu=ImuMotionEstimator(),extrinsic=self.ext,imu_assisted_icp=True)
        first=make_item(monitor,1_000_000_000,0,self.points,(),initial=True); engine.process(first)
        samples=readings(1_000_000_000,[(0,0,.5)]*9)
        relative=gyro_icp_initial_transform(make_item(NavigationHealthMonitor(),1_100_000_000,1_000_000_000,self.points,samples),self.ext,(0,0,0),30_000_000)
        moving=self.points@relative[:3,:3]
        result=engine.process(make_item(monitor,1_100_000_000,1_000_000_000,moving,samples))
        self.assertEqual(odom.last_result.status,OdometryStatus.ACCEPTED)
        self.assertEqual(odom.last_result.registration.initial_guess_source,'imu_rotation')
        self.assertIn('imu_icp_initialization_used',result.provenance); self.assertIn('imu',result.active_sources)
        np.testing.assert_allclose(odom.last_result.local_pose[:3,:3],relative[:3,:3],atol=.025)
        missing=make_item(monitor,1_200_000_000,1_100_000_000,moving+.01,(),available=False)
        result=engine.process(missing)
        self.assertEqual(odom.last_result.registration.initial_guess_source,'identity')
        self.assertIn('imu_icp_initialization_not_used',result.provenance); self.assertNotIn('imu',result.active_sources)

    def test_stale_target_prior_is_not_used(self):
        monitor=NavigationHealthMonitor(); odom=TrackingOdometry(overrides={'voxel_size_m':.1,'min_points':50,'max_correspondence_m':1.})
        odom.process(make_item(monitor,1_000_000_000,0,self.points,(),initial=True))
        item=make_item(monitor,1_100_000_000,1_000_000_000,self.points+.01,readings(1_000_000_000,[(0,0,0)]*9))
        result=odom.process(item,initial_transform=np.eye(4),initial_target_timestamp_ns=ORIGIN,initial_guess_source='imu_rotation')
        self.assertEqual(result.registration.initial_guess_source,'identity')


if __name__=='__main__': unittest.main()
