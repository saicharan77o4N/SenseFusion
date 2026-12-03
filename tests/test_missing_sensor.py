import unittest
import json
import tempfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from src.acquisition.environment_pipeline import EnvironmentalObservation
from src.acquisition.mission_pipeline import MissionObservation
from src.acquisition.numeric_sensor import SensorReading
from src.acquisition.replay_engine import MultimodalObservation
from src.fusion import (Evidence, EvidencePolarity, EvidenceContribution, FusedObservation,
                        FusionEngine, InformationKind, MissingSensorEngine, MissingSensorPipeline)
from src.perception.environment_detector import EnvironmentDetector
from src.perception.perception_pipeline import ComponentResult, PerceptionObservation
from src.sensor_health import SensorHealthMonitor, ReliabilityScorer


class Source:
    def __init__(self):
        self.fusion=FusionEngine(); self.health=SensorHealthMonitor(); self.env_detector=EnvironmentDetector()
    def make(self, now, values=None, *, state='current', stamp=None, gas_missing=False, temperature_missing=False):
        video=MultimodalObservation(now, {})
        stamp=now if stamp is None else stamp
        if values is None:
            gas=temp=None; state='unavailable'; age=None
        else:
            gas=SensorReading('gas',stamp,{k:values[k] for k in ('co_ppm','h2s_ppm','oxygen_percent')},{'source':'synthetic'})
            temp=SensorReading('temperature',stamp,{'temperature_c':values['temperature_c']},{'source':'synthetic'})
            age=now-stamp
            if gas_missing: gas=None
            if temperature_missing: temp=None
        env=EnvironmentalObservation(video,gas,temp,age if gas else None,age if temp else None,state if gas else 'unavailable',state if temp else 'unavailable')
        mission=MissionObservation(env,None,None,'unavailable',False)
        detected=self.env_detector.process(env)
        gas_states={detected.metrics[k].state for k in ('co_ppm','h2s_ppm','oxygen_percent')}
        components={'environment':ComponentResult('success',evidence=detected),
                    'environment_gas':ComponentResult(next(iter(gas_states)) if len(gas_states)==1 else 'partial', stamp if gas else None,evidence={k:detected.metrics[k] for k in ('co_ppm','h2s_ppm','oxygen_percent')}),
                    'environment_temperature':ComponentResult(detected.metrics['temperature_c'].state,stamp if temp else None,evidence={'temperature_c':detected.metrics['temperature_c']})}
        health=self.health.assess_mission(mission,now,components)
        p=PerceptionObservation(now,mission,components,health,reliability=ReliabilityScorer.from_file().assess(health))
        return FusedObservation(p,self.fusion.assess(p))


def values(x=1.): return {'co_ppm':x,'h2s_ppm':x,'oxygen_percent':21.,'temperature_c':20.+x}
def rec(report, metric): return next(x for x in report.reconstructions if x.metric==metric)
def inf(report, target): return next(x for x in report.inferences if x.target==target)


def inject_contribution(fused, task, semantic, *, age=0., weight=.8, disagreement=(), origin='observed'):
    now=fused.perception.timestamp_seconds
    ev=Evidence(task,'mic' if semantic in ('scream','phrase_cue','fire_crackle') else 'rgb',
        'audio' if semantic in ('scream','phrase_cue','fire_crackle') else 'rgb',
        'yamnet' if semantic in ('scream','fire_crackle') else ('speech' if semantic=='phrase_cue' else 'fire'),
        now-age,.8,EvidencePolarity.POSITIVE,'synthetic-window',semantic=semantic,
        model_provenance={'model':'synthetic'},sensor_provenance={'source':'simulated'},origin=origin)
    contribution=EvidenceContribution(ev,age,1.,1.,1.,'success',True,False,weight,())
    assessments=tuple(replace(a,contributions=(contribution,),disagreement=disagreement) if a.task==task else a for a in fused.fusion.assessments)
    return replace(fused,fusion=replace(fused.fusion,assessments=assessments))


class MissingSensorTests(unittest.TestCase):
    def test_observed_history_outage_expiry_and_uncertainty_growth(self):
        src=Source(); engine=MissingSensorEngine()
        for t in (1,2,3):
            report=engine.assess(src.make(t,values(float(t))))
            self.assertEqual(rec(report,'co_ppm').kind,InformationKind.OBSERVED)
        a=rec(engine.assess(src.make(4)), 'co_ppm')
        b=rec(engine.assess(src.make(5)), 'co_ppm')
        self.assertEqual((a.kind,a.value),(InformationKind.INFERRED,3.))
        self.assertEqual([source.value for source in a.sources],[1.,2.,3.])
        self.assertEqual(a.sources[0].provenance['source'],'synthetic')
        self.assertGreater(b.uncertainty_range[1]-b.uncertainty_range[0],a.uncertainty_range[1]-a.uncertainty_range[0])
        self.assertLess(b.confidence_weight,a.confidence_weight)
        self.assertEqual(rec(engine.assess(src.make(7)),'co_ppm').kind,InformationKind.UNKNOWN)

    def test_repeated_invalid_stale_and_inferred_do_not_build_history(self):
        src=Source(); engine=MissingSensorEngine()
        engine.assess(src.make(1,values()))
        engine.assess(src.make(1.5,values(),stamp=1))
        bad=values(); bad['co_ppm']=float('nan')
        engine.assess(src.make(2,bad))
        engine.assess(src.make(3,values(),state='stale',stamp=2))
        self.assertEqual(rec(engine.assess(src.make(4)),'co_ppm').kind,InformationKind.UNKNOWN)
        self.assertEqual(len(engine._history['co_ppm']),1)
        with self.assertRaises(TypeError): engine.assess(engine.assess(src.make(5)))

    def test_inferred_measurement_cannot_enter_observation_history(self):
        source=Source(); fused=source.make(1,values())
        reports=[]
        for assessment in fused.fusion.assessments:
            if assessment.task=='gas_co':
                assessment=replace(assessment,measurements=tuple(replace(ev,origin='inferred') for ev in assessment.measurements))
            reports.append(assessment)
        fused=replace(fused,fusion=replace(fused.fusion,assessments=tuple(reports)))
        engine=MissingSensorEngine(); report=engine.assess(fused)
        self.assertEqual(rec(report,'co_ppm').kind,InformationKind.UNKNOWN)
        self.assertEqual(len(engine._history['co_ppm']),0)

    def test_sensor_replacement_clears_prior_history_even_if_new_reading_invalid(self):
        source=Source(); engine=MissingSensorEngine()
        for t in (1,2,3): engine.assess(source.make(t,values()))
        fused=source.make(4,values())
        env=fused.perception.mission.environment
        gas=replace(env.gas,sensor_id='replacement')
        env=replace(env,gas=gas,gas_state='invalid')
        mission=replace(fused.perception.mission,environment=env)
        fused=replace(fused,perception=replace(fused.perception,mission=mission))
        result=rec(engine.assess(fused),'co_ppm')
        self.assertEqual(result.kind,InformationKind.UNKNOWN)
        self.assertEqual(result.sensor_id,'replacement')

    def test_trend_and_persistence_on_noisy_data(self):
        src=Source(); trend=MissingSensorEngine(method='trend'); persistence=MissingSensorEngine(method='persistence')
        for t,v in ((1,0.),(2,4.),(3,1.)):
            fused=src.make(t,values(v))
            trend.assess(fused); persistence.assess(fused)
        outage=src.make(4)
        self.assertEqual(rec(persistence.assess(outage),'temperature_c').value,21.)
        self.assertEqual(rec(trend.assess(outage),'temperature_c').value,18.)

    def test_individual_and_simultaneous_outages(self):
        for gas_missing,temp_missing in ((True,False),(False,True),(True,True)):
            with self.subTest(gas=gas_missing,temperature=temp_missing):
                src=Source(); engine=MissingSensorEngine()
                for t in (1,2,3): engine.assess(src.make(t,values()))
                report=engine.assess(src.make(4,values(),gas_missing=gas_missing,temperature_missing=temp_missing))
                self.assertEqual(rec(report,'co_ppm').kind,InformationKind.INFERRED if gas_missing else InformationKind.OBSERVED)
                self.assertEqual(rec(report,'temperature_c').kind,InformationKind.INFERRED if temp_missing else InformationKind.OBSERVED)

    def test_trend_outside_range_abstains(self):
        src=Source(); engine=MissingSensorEngine(method='trend')
        for t,v in ((1,99.),(2,99.5),(3,100.)):
            row=values(); row['oxygen_percent']=v
            engine.assess(src.make(t,row))
        result=rec(engine.assess(src.make(4)),'oxygen_percent')
        self.assertEqual(result.kind,InformationKind.UNKNOWN)
        self.assertIn('prediction_outside_plausible_range',result.reasons)

    def test_discontinuous_and_expired_history_must_rebuild(self):
        source=Source(); engine=MissingSensorEngine(method='trend')
        for t in (1,2,8): engine.assess(source.make(t,values(float(t))))
        self.assertEqual(len(engine._history['co_ppm']),1)
        self.assertEqual(rec(engine.assess(source.make(9)),'co_ppm').kind,InformationKind.UNKNOWN)
        source=Source(); engine=MissingSensorEngine()
        for t in (1,2,3): engine.assess(source.make(t,values()))
        result=rec(engine.assess(source.make(14)),'co_ppm')
        self.assertEqual(result.kind,InformationKind.UNKNOWN)
        self.assertEqual(len(result.sources),0)

    def test_metric_specific_uncertainty_settings_and_validation(self):
        source=Source(); engine=MissingSensorEngine()
        for t in (1,2,3): engine.assess(source.make(t,values(10.)))
        report=engine.assess(source.make(4))
        widths={m: rec(report,m).uncertainty_range[1]-rec(report,m).uncertainty_range[0] for m in ('co_ppm','h2s_ppm','oxygen_percent','temperature_c')}
        self.assertAlmostEqual(widths['co_ppm'],1.6)
        self.assertAlmostEqual(widths['h2s_ppm'],.4)
        self.assertAlmostEqual(widths['oxygen_percent'],.2)
        self.assertAlmostEqual(widths['temperature_c'],.7)
        cfg=json.loads(Path('config/missing_sensor.json').read_text(encoding='utf-8'))
        cfg['uncertainty_by_metric']['co_ppm']['floor']=-1
        f=tempfile.NamedTemporaryFile(mode='w',suffix='.json',delete=False); json.dump(cfg,f); f.close()
        self.addCleanup(Path(f.name).unlink,missing_ok=True)
        with self.assertRaises(ValueError): MissingSensorEngine(f.name)

    def test_cross_modal_rules_conflicts_and_no_recursive_inference(self):
        src=Source(); engine=MissingSensorEngine(); baseline=src.make(1)
        scream=inject_contribution(baseline,'distress','scream')
        person=inf(engine.assess(scream),'human_presence')
        self.assertEqual(person.kind,InformationKind.INFERRED)
        self.assertAlmostEqual(person.support,.4)
        self.assertEqual(person.sources[0].sensor_provenance['source'],'simulated')
        for task,semantic,target in (('fire','fire_crackle','combustion_activity'),('fire','fire','thermal_hazard'),('smoke','smoke','combustion_environment')):
            result=engine.assess(inject_contribution(baseline,task,semantic))
            self.assertEqual(inf(result,target).kind,InformationKind.INFERRED)
        conflicted=inject_contribution(baseline,'distress','scream',disagreement=('conflict',))
        conflict_result=inf(engine.assess(conflicted),'human_presence')
        self.assertEqual(conflict_result.kind,InformationKind.UNKNOWN)
        self.assertIn('conflict',conflict_result.uncertainty)
        recursive=inject_contribution(baseline,'distress','scream',origin='inferred')
        self.assertEqual(inf(engine.assess(recursive),'human_presence').kind,InformationKind.UNKNOWN)
        smoke=engine.assess(inject_contribution(baseline,'smoke','smoke'))
        self.assertTrue(all(x.kind is InformationKind.UNKNOWN for x in smoke.reconstructions))
        aged=inject_contribution(baseline,'distress','scream',age=1,weight=.4)
        self.assertLess(inf(engine.assess(aged),'human_presence').support,person.support)

    def test_scream_does_not_override_available_rgb_or_infer_location(self):
        from tests.test_fusion import item
        perception=item(detections=False)
        baseline=FusedObservation(perception,FusionEngine().assess(perception))
        result=inf(MissingSensorEngine().assess(inject_contribution(baseline,'distress','scream')),'human_presence')
        self.assertEqual(result.kind,InformationKind.UNKNOWN)
        self.assertIn('target_not_unavailable',result.uncertainty)

    def test_unknown_reliability_and_skipped_or_empty_direct_results(self):
        from tests.test_fusion import item
        from src.sensor_health import Eligibility, HealthDomain
        healthy=item(detections=False)
        base=FusedObservation(healthy,FusionEngine().assess(healthy))
        result=inf(MissingSensorEngine().assess(inject_contribution(base,'distress','scream')),'human_presence')
        self.assertEqual(result.kind,InformationKind.UNKNOWN)
        self.assertIn('direct_state:direct_success_no_positive',result.uncertainty)
        skipped=item(status='skipped',detections=False)
        base=FusedObservation(skipped,FusionEngine().assess(skipped))
        result=inf(MissingSensorEngine().assess(inject_contribution(base,'distress','scream')),'human_presence')
        self.assertEqual(result.kind,InformationKind.UNKNOWN)
        self.assertIn('direct_state:direct_inference_skipped',result.uncertainty)
        rel=replace(healthy.reliability,observations=tuple(replace(x,eligibility=Eligibility.UNKNOWN,score=None) if x.domain == HealthDomain.PHYSICAL_SENSOR and x.modality=='rgb' else x for x in healthy.reliability.observations))
        unknown=replace(healthy,reliability=rel)
        base=FusedObservation(unknown,FusionEngine().assess(unknown))
        result=inf(MissingSensorEngine().assess(inject_contribution(base,'distress','scream')),'human_presence')
        self.assertEqual(result.kind,InformationKind.INFERRED)
        self.assertIn('direct_state:sensor_reliability_unknown',result.uncertainty)

    def test_stale_invalid_informationless_and_unknown_direct_sensor(self):
        import numpy as np
        from tests.test_fusion import item
        from src.sensor_health import HealthAspect, HealthDomain, HealthState
        for state,aspect,label in ((HealthState.STALE,HealthAspect.FRESHNESS,'sensor_stale'),
                                   (HealthState.INVALID,HealthAspect.VALIDITY,'sensor_invalid')):
            p=item(detections=False)
            h=replace(p.health,observations=tuple(replace(x,state=state) if x.modality=='rgb' and x.aspect is aspect else x for x in p.health.observations))
            p=replace(p,health=h,reliability=ReliabilityScorer.from_file().assess(h))
            fused=FusedObservation(p,FusionEngine().assess(p))
            result=inf(MissingSensorEngine().assess(inject_contribution(fused,'distress','scream')),'human_presence')
            self.assertEqual(result.kind,InformationKind.INFERRED)
            self.assertIn('direct_state:'+label,result.uncertainty)
        p=item(image=np.zeros((32,32,3),np.uint8),detections=False)
        result=inf(MissingSensorEngine().assess(inject_contribution(FusedObservation(p,FusionEngine().assess(p)),'distress','scream')),'human_presence')
        self.assertIn('direct_state:sensor_informationless',result.uncertainty)
        p=replace(item(detections=False),health=None)
        result=inf(MissingSensorEngine().assess(inject_contribution(FusedObservation(p,FusionEngine().assess(p)),'distress','scream')),'human_presence')
        self.assertIn('direct_state:sensor_health_unknown',result.uncertainty)

    def test_thermal_skip_does_not_imply_sensor_missing(self):
        from tests.test_fusion import item
        p=item(detections=False)
        p.components['thermal']=replace(p.components['thermal'],status='skipped')
        fused=FusedObservation(p,FusionEngine().assess(p))
        result=inf(MissingSensorEngine().assess(inject_contribution(fused,'fire','fire')),'thermal_hazard')
        self.assertEqual(result.kind,InformationKind.UNKNOWN)
        self.assertIn('direct_state:direct_inference_skipped',result.uncertainty)
        p=item(detections=False)
        p.components['thermal']=replace(p.components['thermal'],evidence=SimpleNamespace(method='ordered_lut',candidates=()))
        fused=FusedObservation(p,FusionEngine().assess(p))
        result=inf(MissingSensorEngine().assess(inject_contribution(fused,'fire','fire')),'thermal_hazard')
        self.assertEqual(result.kind,InformationKind.UNKNOWN)
        self.assertIn('direct_state:direct_success_no_positive',result.uncertainty)

    def test_observed_conflicts_are_not_silenced(self):
        fused=inject_contribution(Source().make(1),'person','person')
        assessments=tuple(replace(a,disagreement=('comparable_conflict',),uncertainty=()) if a.task=='person' else a for a in fused.fusion.assessments)
        report=MissingSensorEngine().assess(replace(fused,fusion=replace(fused.fusion,assessments=assessments)))
        result=inf(report,'human_presence')
        self.assertEqual(result.kind,InformationKind.OBSERVED)
        self.assertIn('comparable_conflict',result.uncertainty)
        self.assertIn('direct_evidence_conflict',result.uncertainty)

    def test_numerical_conflict_preserved_and_blocks_extrapolation(self):
        source=Source(); engine=MissingSensorEngine()
        for t in (1,2): engine.assess(source.make(t,values()))
        fused=source.make(3,values())
        reports=tuple(replace(a,disagreement=('measurement_conflict',)) if a.task=='gas_co' else a for a in fused.fusion.assessments)
        report=engine.assess(replace(fused,fusion=replace(fused.fusion,assessments=reports)))
        self.assertEqual(rec(report,'co_ppm').kind,InformationKind.OBSERVED)
        self.assertIn('measurement_conflict',rec(report,'co_ppm').reasons)
        outage=source.make(4)
        reports=tuple(replace(a,disagreement=('measurement_conflict',)) if a.task=='gas_co' else a for a in outage.fusion.assessments)
        result=rec(engine.assess(replace(outage,fusion=replace(outage.fusion,assessments=reports))),'co_ppm')
        self.assertEqual(result.kind,InformationKind.UNKNOWN)
        self.assertIn('source_evidence_conflict',result.reasons)
        self.assertEqual(rec(engine.assess(source.make(5)),'co_ppm').kind,InformationKind.UNKNOWN)

    def test_person_observation_does_not_infer_distress(self):
        fused=inject_contribution(Source().make(1),'person','person')
        report=MissingSensorEngine().assess(fused)
        self.assertEqual(inf(report,'human_presence').kind,InformationKind.OBSERVED)
        self.assertFalse(any(x.rule_id == 'audio_distress_to_person' for x in report.inferences))

    def test_wrapper_and_unknown_without_observations(self):
        source=Source(); item=source.make(1)
        class Input:
            def __init__(self): self.items=iter((item,None)); self.closed=False
            def read(self): return next(self.items)
            def close(self): self.closed=True
        input=Input()
        with MissingSensorPipeline(input) as wrapper:
            self.assertEqual(rec(wrapper.read().missing,'co_ppm').kind,InformationKind.UNKNOWN)
            self.assertIsNone(wrapper.read())
        self.assertTrue(input.closed)


if __name__ == '__main__': unittest.main()
