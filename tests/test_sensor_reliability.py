import unittest
from types import SimpleNamespace

from src.sensor_health import (Eligibility, HealthAspect as A, HealthDomain as D,
    HealthState as S, ReliabilityScorer, SensorHealthMonitor, SensorHealthObservation, SensorHealthReport)


def health(aspect, state, *, sensor='mic', modality='audio', metrics=None, domain=None, reasons=()):
    if domain is None:
        domain = D.PHYSICAL_SENSOR if aspect in (A.AVAILABILITY, A.FRESHNESS) else D.DATA_QUALITY
    return SensorHealthObservation(sensor, modality, domain, aspect, state, 1., 1., 0., {'source': 'synthetic'}, reasons, metrics or {})


def report(*items):
    return SensorHealthReport(1., tuple(items))


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.scorer = ReliabilityScorer.from_file()

    def observations(self, quality=S.HEALTHY, stability=S.HEALTHY, validity=S.HEALTHY, availability=S.HEALTHY, freshness=S.HEALTHY):
        return [health(A.AVAILABILITY, availability), health(A.FRESHNESS, freshness), health(A.VALIDITY, validity),
                health(A.SIGNAL_QUALITY, quality), health(A.TEMPORAL_STABILITY, stability)]

    def test_healthy_degraded_unknown_and_recovering(self):
        for quality, stability, expected in ((S.HEALTHY, S.HEALTHY, 1), (S.DEGRADED, S.HEALTHY, .6),
                                              (S.DEGRADED, S.DEGRADED, .4), (S.UNKNOWN, S.UNKNOWN, 1)):
            result = self.scorer.assess(report(*self.observations(quality, stability))).observations[0]
            self.assertAlmostEqual(result.score, expected)
            self.assertEqual(result.eligibility, Eligibility.ELIGIBLE)
            self.assertEqual(result.factors[-1].state, stability)
        recovered = self.scorer.assess(report(*self.observations(availability=S.RECOVERING))).observations[0]
        self.assertEqual(recovered.score, 1)
        self.assertEqual(recovered.provenance['source'], 'synthetic')

    def test_hard_gates_and_missing_health(self):
        for field, state in (('availability', S.UNAVAILABLE), ('freshness', S.STALE), ('validity', S.INVALID), ('availability', S.FAILED)):
            item = self.scorer.assess(report(*self.observations(**{field: state}))).observations[0]
            self.assertEqual((item.score, item.eligibility), (0, Eligibility.INELIGIBLE))
        unknown = self.scorer.assess(report(health(A.VALIDITY, S.UNKNOWN, reasons=('assessment_error',)))).observations[0]
        self.assertEqual((unknown.score, unknown.eligibility), (None, Eligibility.UNKNOWN))
        items = self.observations()
        items[3] = health(A.SIGNAL_QUALITY, S.UNKNOWN, reasons=('assessment_error: malformed',))
        self.assertEqual(self.scorer.assess(report(*items)).observations[0].eligibility, Eligibility.UNKNOWN)
        self.assertIn('health_report_unavailable', self.scorer.assess(None, 1).reasons)

    def test_gas_metrics_independent_but_shared_gates_apply(self):
        items = [health(A.AVAILABILITY, S.HEALTHY, sensor='gas', modality='gas'),
                 health(A.FRESHNESS, S.HEALTHY, sensor='gas', modality='gas'),
                 health(A.VALIDITY, S.INVALID, sensor='gas', modality='gas', metrics={'co_ppm_valid': 0., 'h2s_ppm_valid': 1., 'oxygen_percent_valid': 1.})]
        scores = {x.metric: x for x in self.scorer.assess(report(*items)).observations}
        self.assertEqual(scores[None].score, 0)
        self.assertEqual(scores['co_ppm'].score, 0)
        self.assertEqual(scores['h2s_ppm'].score, 1)
        self.assertEqual(scores['oxygen_percent'].score, 1)
        items[2] = health(A.VALIDITY, S.HEALTHY, sensor='gas', modality='gas')
        scores = {x.metric: x for x in self.scorer.assess(report(*items)).observations}
        self.assertEqual(scores['co_ppm'].eligibility, Eligibility.UNKNOWN)
        items[1] = health(A.FRESHNESS, S.STALE, sensor='gas', modality='gas')
        self.assertTrue(all(x.score == 0 for x in self.scorer.assess(report(*items)).observations))

    def test_detector_separation_and_polling(self):
        detector = health(A.EXECUTION, S.FAILED, sensor='yamnet', modality='audio', domain=D.AI_DETECTOR)
        source = report(*self.observations(), detector)
        first = self.scorer.assess(source)
        self.assertEqual(first, self.scorer.assess(source))
        scores = {x.sensor_id: x.score for x in first.observations}
        self.assertEqual(scores, {'mic': 1., 'yamnet': 0.})
        skipped = health(A.EXECUTION, S.UNKNOWN, sensor='yamnet', modality='audio', domain=D.AI_DETECTOR, reasons=('inference_skipped',))
        self.assertIsNone(self.scorer.assess(report(skipped)).observations[0].score)

    def test_three_audio_consumers_do_not_create_physical_microphones(self):
        detectors = [health(A.EXECUTION, state, sensor=name, modality='audio', domain=D.AI_DETECTOR,
                            reasons=('inference_' + status,)) for name, state, status in
                     (('yamnet', S.UNKNOWN, 'skipped'), ('ast', S.UNKNOWN, 'pending'), ('speech', S.HEALTHY, 'no_speech'))]
        items = self.scorer.assess(report(*self.observations(), *detectors)).observations
        self.assertEqual(len([x for x in items if x.domain is D.PHYSICAL_SENSOR and x.modality == 'audio']), 1)
        self.assertEqual({x.sensor_id: x.score for x in items if x.domain is D.AI_DETECTOR}, {'yamnet': None, 'ast': None, 'speech': 1.})

    def test_upstream_invalid_and_failed_gate_gas_even_with_values(self):
        for state in ('invalid', 'failed'):
            sensor = SimpleNamespace(sensor_id='gas', timestamp_seconds=1., measurements={'co_ppm': 1., 'h2s_ppm': 2., 'oxygen_percent': 20.}, provenance={})
            env = SimpleNamespace(video=SimpleNamespace(frames={}), gas=sensor, temperature=None, gas_state=state)
            health_report = SensorHealthMonitor().assess_mission(SimpleNamespace(environment=env, audio=None), 1.)
            scores = [x for x in self.scorer.assess(health_report).observations if x.modality == 'gas']
            self.assertTrue(scores)
            self.assertTrue(all(x.score == 0 for x in scores))

    def test_invalid_configuration(self):
        with self.assertRaises(ValueError):
            ReliabilityScorer({'audio': {'quality': float('nan'), 'stability': 0}})


if __name__ == '__main__':
    unittest.main()
