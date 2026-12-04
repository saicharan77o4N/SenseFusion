import unittest
from pathlib import Path

from src.navigation.imu_motion import load_extrinsic
from scripts.evaluate_moving_initialization import synthetic


class MovingEvaluationTests(unittest.TestCase):
    def test_noisy_jittered_anchor_and_withheld_prediction(self):
        ext=load_extrinsic(Path('data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml'))
        result=synthetic(ext); anchor=result['anchor']
        self.assertIsNotNone(anchor); self.assertTrue(anchor['timestamp_matches'])
        self.assertTrue(anchor['frame_matches']); self.assertTrue(anchor['imu_origin_matches_pose'])
        self.assertTrue(anchor['lidar_and_imu_origins_distinct'])
        self.assertEqual(len(result['accepted_anchor_checks']),result['accepted_windows'])
        self.assertTrue(all(all(check[k] for k in ('timestamp_matches','segment_matches','imu_position_matches_extrinsic','imu_orientation_matches_extrinsic')) for check in result['accepted_anchor_checks']))
        predictions=anchor['predictions']
        self.assertEqual([p['status'] for p in predictions],['translation']*5+['expired'])
        self.assertTrue(all(p['coordinate_frame']=='lidar_segment_0' for p in predictions[:5]))
        self.assertLess(predictions[4]['imu_error_m'],.01)


if __name__=='__main__': unittest.main()
