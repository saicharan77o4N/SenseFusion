import unittest
from dataclasses import replace
from unittest.mock import patch

from scripts import evaluate_comparative as evaluation
from scripts.evaluate_fusion import build
from scripts.evaluate_missing_sensor import SyntheticSource
from src.sensor_health import Eligibility, HealthDomain


class ComparativeEvaluationTests(unittest.TestCase):
    def test_fixed_baseline_changes_only_eligible_physical_weights(self):
        original=build('healthy')
        observations=tuple(replace(r,score=.4) if r.domain==HealthDomain.PHYSICAL_SENSOR and r.eligibility==Eligibility.ELIGIBLE else r
                           for r in original.reliability.observations)
        original=replace(original,reliability=replace(original.reliability,observations=observations))
        fixed=evaluation.fixed_weights(original)
        self.assertIs(fixed.mission,original.mission)
        self.assertIs(fixed.components,original.components)
        self.assertIs(fixed.health,original.health)
        for before,after in zip(original.reliability.observations,fixed.reliability.observations):
            if before.domain==HealthDomain.PHYSICAL_SENSOR and before.eligibility==Eligibility.ELIGIBLE:
                self.assertEqual(after,replace(before,score=1.))
            else: self.assertEqual(after,before)

    def test_three_arms_consume_same_observation_and_detector_outputs(self):
        observation=build('healthy'); comparison=evaluation.Comparison()
        seen=[]
        for engine in comparison.engines.values():
            original=engine.assess
            def inspect(p,original=original):
                seen.append((p.timestamp_seconds,p.mission,p.components))
                return original(p)
            engine.assess=inspect
        comparison.observe(observation)
        self.assertEqual(len(seen),3)
        self.assertTrue(all(t==observation.timestamp_seconds and mission is observation.mission and components is observation.components
                            for t,mission,components in seen))

    def test_holdout_never_passes_withheld_rows_to_perception(self):
        rows=[(float(i),{'co_ppm':float(i),'h2s_ppm':1.,'oxygen_percent':21.,'temperature_c':22.}) for i in range(20)]
        calls=[]; original=SyntheticSource.read
        def read(source,t,values,**kwargs):
            calls.append((t,values))
            return original(source,t,values,**kwargs)
        with patch.object(SyntheticSource,'read',read):
            result=evaluation.holdout(rows)
        self.assertIn('co_ppm',result)
        self.assertEqual(len(calls),4*4*12)
        for start in range(0,len(calls),12):
            self.assertTrue(all(v is not None for _,v in calls[start:start+8]))
            self.assertTrue(all(v is None for _,v in calls[start+8:start+12]))


if __name__=='__main__': unittest.main()
