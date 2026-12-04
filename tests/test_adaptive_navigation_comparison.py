import unittest
import numpy as np

from scripts.evaluate_adaptive_navigation import synthetic


class AdaptiveComparisonTests(unittest.TestCase):
    def test_complete_transitions_and_retained_correction(self):
        result=synthetic(); rows=result['arms']['adaptive']['rows']
        self.assertTrue(any(r['gps_alignment_available'] for r in rows))
        self.assertTrue(any('gps_correction_updated' in r['provenance'] and 'gps' in r['sources'] for r in rows))
        predicted=[r for r in rows if r['position_kind']=='predicted']
        self.assertEqual(len(predicted),5)
        self.assertLessEqual(max(r['prediction_horizon_s'] for r in predicted),.5)
        self.assertTrue(all(r['sources']==('imu',) for r in predicted))
        for r in predicted:
            np.testing.assert_allclose(np.asarray(r['position_m'])-r['uncorrected_imu_position_m'],r['correction_m'],atol=1e-10)
            self.assertIn('gps_correction_retained',r['provenance'])
        self.assertTrue(any(r['mode']=='gps_only' for r in rows))
        failed=[r for r in rows if 5_400_000_000<=r['relative_ns']<5_800_000_000]
        self.assertTrue(all(r['mode']=='unavailable' and not r['sources'] and r['position_m'] is None and not r['orientation_available'] for r in failed))
        for r in rows:
            if 'gps_correction_retained' in r['provenance'] and r['position_frame']!='synthetic_gps':
                self.assertNotIn('gps',r['sources'])
        new_segment=next(r for r in rows if r['segment']==1)
        self.assertFalse(new_segment['continuity']); self.assertFalse(new_segment['gps_alignment_available'])
        restored=[next(r for r in rows if r['relative_ns']==t) for t in (3_900_000_000,4_000_000_000,4_100_000_000)]
        np.testing.assert_allclose([r['reliability']['lidar'] for r in restored],(.25,.5,.75),atol=1e-12)
        for a,b in zip(rows,rows[1:]):
            if a['segment']==b['segment'] and a['segment'] is not None:
                self.assertLessEqual(np.linalg.norm(np.asarray(b['correction_m'])-a['correction_m']),.05+1e-12)


if __name__=='__main__': unittest.main()
