import unittest

from scripts.evaluate_imu_icp import failure_summary


class ImuIcpEvaluationTests(unittest.TestCase):
    def test_failure_summary_uses_actual_removed_samples_at_boundaries(self):
        rows=[{'timestamp_ns':1,'relative_ns':100,'imu_sample_count':10,'initial_guess':'imu_rotation','prior_generated':True,'status':'accepted'},
              {'timestamp_ns':2,'relative_ns':200,'imu_sample_count':0,'initial_guess':'identity','prior_generated':False,'status':'accepted'},
              {'timestamp_ns':3,'relative_ns':300,'imu_sample_count':2,'initial_guess':'identity','prior_generated':False,'status':'accepted'},
              {'timestamp_ns':4,'relative_ns':400,'imu_sample_count':10,'initial_guess':'imu_rotation','prior_generated':True,'status':'accepted'}]
        report=failure_summary({'trajectory':rows},100,300,{1:10,2:10,3:10,4:10})
        self.assertEqual(report['initial_guesses'],{'imu_rotation':1,'identity':1})
        self.assertEqual(report['affected_initial_guesses'],{'identity':2})
        self.assertTrue(report['identity_fallback_all_affected_registrations'])
        self.assertEqual(report['recovery_imu_prior_accepted'],1)


if __name__=='__main__': unittest.main()
