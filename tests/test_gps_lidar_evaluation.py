import unittest

from scripts.evaluate_gps_lidar_alignment import synthetic


class GpsLidarEvaluationTests(unittest.TestCase):
    def test_deterministic_outage_comparison(self):
        result=synthetic()
        self.assertIsNotNone(result['first_alignment_index'])
        self.assertEqual(result['position_comparison_count'],result['observations'])
        self.assertLess(result['corrected_rmse_m'],result['lidar_only_rmse_m'])
        self.assertLessEqual(result['max_correction_step_m'],.05+1e-12)
        self.assertEqual(result['non_new_gps_correction_changes'],0)
        self.assertEqual(result['outage_correction_changes'],0)
        self.assertEqual(result['outage_continuous_positions'],40)
        self.assertTrue(result['restoration_continuity'])
        self.assertGreater(result['restoration_correction_step_m'],0)


if __name__=='__main__': unittest.main()
