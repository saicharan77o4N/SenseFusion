"""Step 37C.2 tests using actual sensor generation and controlled delivery fixtures."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from src.fusion import FusionEngine, InformationKind
from src.rescue import MissionIdentity, events_from_fusion
from src.sensor_health import Eligibility, RecoveryState
from src.simulation import SimulatedSensors
from src.simulation.sensors import AcousticCue, ThermalCue, NS
from src.simulation.perception import SimulatedPerception, PROVENANCE
from src.perception.detection import DetectionResult

ROOT = Path(__file__).resolve().parents[1]


def assessment(item, name):
    return next(a for a in item.fused.fusion.assessments if a.task == name)


def reconstruction(item, metric):
    return next(r for r in item.missing.reconstructions if r.metric == metric)


def override(poll, modality, transform):
    """Replace one due sensor payload; keep exact shared delivery identity."""
    old = next(d for d in poll.updates if d.modality == modality)
    new = replace(old, measurement=replace(old.measurement, payload=transform(old.measurement.payload)))
    return replace(poll, updates=tuple(new if d.modality==modality else d for d in poll.updates),
                   latest=tuple(new if d.modality==modality else d for d in poll.latest))


class SimulatedPerceptionTests(unittest.TestCase):
    def sampler(self, intervals=()):
        if not intervals: return SimulatedSensors()
        tmp = TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        cfg = json.loads((ROOT/'config/simulation/sensors_37b.json').read_text())
        cfg['failures'] = [dict(modality=m, mode=mode, start_ns=a, end_ns=b) for m,mode,a,b in intervals]
        path = Path(tmp.name)/'sensors.json'; path.write_text(json.dumps(cfg))
        return SimulatedSensors(config_path=path)

    def replay(self, source, bridge, end):
        results = {}
        while (t := source.next_sample_ns()) is not None and t <= end:
            item = bridge.process(source.poll(t))
            if item is not None: results[t] = item
        return results

    def test_real_sensor_proxy_observed_person_and_identity(self):
        s=self.sampler(); poll=s.poll(0); item=SimulatedPerception().process(poll)
        c, = assessment(item,'person').contributions
        rgb=next(d.measurement for d in poll.latest if d.modality=='rgb')
        self.assertTrue(c.eligible); self.assertFalse(c.cached)
        self.assertEqual(c.evidence.measurement_id,rgb.measurement_id)
        self.assertEqual(c.evidence.detector,'sim_rgb_person')
        self.assertEqual(c.evidence.model_provenance['source'],PROVENANCE)
        self.assertEqual(assessment(item,'explosion_like').coverage,0)
        self.assertIsNone(assessment(item,'explosion_like').support)

    def test_held_evidence_is_cached_and_no_navigation_only_fusion_tick(self):
        s=self.sampler(); p=SimulatedPerception(); p.process(s.poll(0))
        self.assertIsNone(p.process(s.poll(10_000_000)))
        # A 5 Hz thermal sample coincides with RGB, but audio is held at 0.
        r=self.replay(s,p,200_000_000)
        self.assertNotIn(20_000_000,r)
        self.assertEqual(set(r),{100_000_000,200_000_000})
        self.assertEqual(r[100_000_000].fused.perception.components['sim_acoustic_fire'].status,'repeated')
        self.assertEqual(reconstruction(r[100_000_000],'co_ppm').source_timestamps,(0.,))

    def test_real_numeric_measurement_and_demonstration_rule(self):
        poll=self.sampler().poll(0)
        poll=override(poll,'gas',lambda r:replace(r,measurements={**r.measurements,'co_ppm':110.}))
        item=SimulatedPerception().process(poll)
        self.assertEqual(reconstruction(item,'co_ppm').value,110.)
        self.assertEqual(reconstruction(item,'co_ppm').kind,InformationKind.OBSERVED)
        events=events_from_fusion(item.fused,MissionIdentity('sim','a',True),missing=item.missing)
        e=next(e for e in events if e.semantic=='co_ppm')
        self.assertEqual(e.severity,'critical');self.assertIsNone(e.location)
        self.assertEqual(e.evidence[0].measurement_id,next(d.measurement.measurement_id for d in poll.latest if d.modality=='gas'))

    def test_thermal_and_acoustic_proxy_provenance(self):
        poll=self.sampler().poll(0)
        poll=override(poll,'thermal',lambda _: (ThermalCue((.1,.2,.3,.4),65.),))
        poll=override(poll,'audio',lambda _: (AcousticCue('fire_crackle',.4),AcousticCue('distress',.5)))
        item=SimulatedPerception().process(poll)
        for task in ('thermal_hazard','fire','distress'):
            c=next(c for c in assessment(item,task).contributions if c.eligible)
            self.assertTrue(c.evidence.detector.startswith('sim_'))
            self.assertGreater(c.weight,0)
        self.assertEqual(assessment(item,'thermal_hazard').coverage,1.)
        self.assertEqual(assessment(item,'explosion_like').coverage,0.)
        self.assertIsNone(assessment(item,'explosion_like').support)

    def test_rgb_unavailable_and_distress_infers_not_observes(self):
        s=self.sampler([('rgb','unavailable',0,NS)])
        poll=override(s.poll(0),'audio',lambda _: (AcousticCue('distress',.8),))
        item=SimulatedPerception().process(poll)
        self.assertIsNone(assessment(item,'person').support)
        inference=next(i for i in item.missing.inferences if i.target=='human_presence')
        self.assertEqual(inference.kind,InformationKind.INFERRED)
        self.assertEqual(inference.rule_id,'simulated_distress_to_person')
        e=next(e for e in events_from_fusion(item.fused,MissionIdentity('sim','a',True),missing=item.missing) if e.kind.value=='person')
        self.assertEqual(e.information_kind,InformationKind.INFERRED);self.assertIsNone(e.location)

    def test_empty_rgb_does_not_imply_absence_or_infer_missing_camera(self):
        poll=override(self.sampler().poll(0),'rgb',lambda _: DetectionResult('success'))
        poll=override(poll,'audio',lambda _: (AcousticCue('distress',.8),))
        item=SimulatedPerception().process(poll)
        self.assertIsNone(assessment(item,'person').support)
        self.assertEqual(next(i for i in item.missing.inferences if i.target=='human_presence').kind,InformationKind.UNKNOWN)

    def test_dropout_reconstruction_expires_and_recovers(self):
        s=self.sampler([('gas','unavailable',2*NS,7*NS)])
        r=self.replay(s,SimulatedPerception(),10*NS)
        self.assertEqual(reconstruction(r[2*NS],'co_ppm').kind,InformationKind.INFERRED)
        self.assertTrue(all(t<2 for t in reconstruction(r[2*NS],'co_ppm').source_timestamps))
        self.assertEqual(reconstruction(r[5*NS],'co_ppm').kind,InformationKind.UNKNOWN)
        self.assertNotEqual(reconstruction(r[7*NS],'co_ppm').kind,InformationKind.OBSERVED)
        self.assertEqual(reconstruction(r[9*NS],'co_ppm').kind,InformationKind.OBSERVED)

    def test_blackout_and_frozen_exclude_cached_positive(self):
        for mode in ('blackout','frozen','unavailable'):
            with self.subTest(mode=mode):
                s=self.sampler([('rgb',mode,100_000_000,500_000_000)])
                r=self.replay(s,SimulatedPerception(),NS)
                self.assertGreater(assessment(r[0],'person').support,0)
                self.assertIsNone(assessment(r[100_000_000],'person').support)
                self.assertIsNone(assessment(r[500_000_000],'person').support)
                self.assertGreater(assessment(r[900_000_000],'person').support,0)

    def test_noise_degrades_reliability_not_fake_pixel_statistics(self):
        s=self.sampler([('rgb','noise',0,NS)])
        p=SimulatedPerception().process(s.poll(0)).fused.perception
        rel=next(r for r in p.reliability.observations if r.modality=='rgb' and r.sensor_id=='sim_rgb')
        self.assertEqual(rel.eligibility,Eligibility.ELIGIBLE); self.assertLess(rel.score,1)
        self.assertFalse(any(x.metrics and ('brightness' in x.metrics or 'contrast' in x.metrics) for x in p.health.observations))

    def test_future_identity_and_backlogged_poll_rejected(self):
        p=SimulatedPerception();s=self.sampler()
        with self.assertRaises(ValueError):p.process(s.poll(NS))
        p=SimulatedPerception();s=self.sampler();poll=s.poll(0)
        d=next(x for x in poll.latest if x.modality=='rgb')
        bad=replace(d,measurement=replace(d.measurement,timestamp_ns=1))
        with self.assertRaises(ValueError):p.process(replace(poll,latest=tuple(bad if x is d else x for x in poll.latest)))
        p.process(poll)
        with self.assertRaises(ValueError):p.process(poll)

    def test_unannounced_held_change_rejected(self):
        p=SimulatedPerception();s=self.sampler();p.process(s.poll(0));poll=s.poll(10_000_000)
        d=next(x for x in poll.latest if x.modality=='rgb')
        bad=replace(d,measurement=replace(d.measurement,measurement_id='changed'))
        with self.assertRaises(ValueError):p.process(replace(poll,latest=tuple(bad if x is d else x for x in poll.latest)))

    def test_invalid_proxy_does_not_admit_evidence(self):
        poll=override(self.sampler().poll(0),'thermal',lambda _: (ThermalCue((.1,.1,.9,.9),float('nan')),))
        item=SimulatedPerception().process(poll)
        self.assertIsNone(assessment(item,'thermal_hazard').support)
        self.assertEqual(assessment(item,'thermal_hazard').coverage,0.)

    def test_all_perception_modalities_missing_abstain_then_expire(self):
        modes = ('rgb','thermal','audio','gas','temperature')
        s=self.sampler([(m,'unavailable',2*NS,7*NS) for m in modes])
        r=self.replay(s,SimulatedPerception(),6*NS)
        for t in (2*NS,6*NS):
            self.assertTrue(all(a.support is None and a.coverage == 0 for a in r[t].fused.fusion.assessments))
            events=events_from_fusion(r[t].fused,MissionIdentity('sim','a',True),missing=r[t].missing)
            self.assertFalse(any(e.information_kind == InformationKind.OBSERVED for e in events))
        self.assertTrue(all(x.kind == InformationKind.UNKNOWN for x in r[6*NS].missing.reconstructions))

    def test_missing_thermal_uses_rgb_fire_as_inference_only(self):
        from src.perception.detection import Detection
        s=self.sampler([('thermal','unavailable',0,NS)])
        poll=s.poll(0)
        fire=Detection(1,'fire',.8,(.1,.1,.4,.4),'sim_rgb',0.,{'source':PROVENANCE})
        poll=override(poll,'rgb',lambda _:DetectionResult('success',(fire,)))
        item=SimulatedPerception().process(poll)
        inf=next(x for x in item.missing.inferences if x.target=='thermal_hazard')
        self.assertEqual(inf.kind,InformationKind.INFERRED)
        self.assertIsNone(assessment(item,'thermal_hazard').support)
        self.assertEqual(inf.sources[0].detector,'sim_rgb_fire')

    def test_restart_reproducibility_and_no_truth_fields(self):
        a=SimulatedPerception().process(self.sampler().poll(0))
        b=SimulatedPerception().process(self.sampler().poll(0))
        self.assertEqual(a.fused.fusion,b.fused.fusion);self.assertEqual(a.missing,b.missing)
        events=events_from_fusion(a.fused,MissionIdentity('sim','a',True),missing=a.missing)
        self.assertTrue(all(e.location is None for e in events))
        payload=repr(a)
        for text in ('worker_east','worker_west','fallen_pallets','GroundTruthFrame','rotation_world_from_body'):
            self.assertNotIn(text,payload)
        self.assertEqual(FusionEngine().thermal_methods,('ordered_lut',))


if __name__=='__main__': unittest.main()
