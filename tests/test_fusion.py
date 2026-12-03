import unittest
import json
import tempfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from src.fusion import Evidence, EvidencePolarity, FusionEngine, FusionPipeline
from src.perception.detection import Detection, DetectionResult
from src.perception.perception_pipeline import ComponentResult, PerceptionObservation, PerceptionPipeline
from src.acquisition.failure_injection import FailureInjector, FailureInterval, FailureMode
from src.perception.environment_detector import EnvironmentDetector
from src.sensor_health import SensorHealthMonitor, ReliabilityScorer
from tests.test_failure_injection import mission as make_mission


def item(t=1., *, status='success', image=None, epoch=0, revision='', detections=True):
    mission = make_mission(t)
    rng = np.random.default_rng(42)
    if image is None: image = rng.integers(20, 230, (32,32,3), dtype=np.uint8)
    frames = mission.environment.video.frames
    frames['rgb'] = replace(frames['rgb'], frame=image, content_revision=revision)
    frames['thermal'] = replace(frames['thermal'], frame=rng.integers(20,230,(32,32,3),dtype=np.uint8))
    d = Detection(0,'person',.8,(1.,1.,10.,10.),'rgb',t,{'model':'demo'})
    result = DetectionResult('success', (d,) if detections else ())
    components = {'person':ComponentResult(status,t,evidence=result,measurement_id=f'rgb|{int(t*10)}|{t}',content_revision=revision),
                  'fire':ComponentResult('success', t, evidence=DetectionResult('success', ()), measurement_id=f'rgb|{int(t*10)}|{t}',content_revision=revision),
                  'thermal':ComponentResult('success', t, evidence=SimpleNamespace(method='unverified',candidates=()), measurement_id=f'thermal|{int(t*10)}|{t}',content_revision=''),
                  'yamnet':ComponentResult('unavailable'), 'ast':ComponentResult('unavailable'),
                  'speech':ComponentResult('unavailable'), 'environment_gas':ComponentResult('unavailable'),
                  'environment_temperature':ComponentResult('unavailable')}
    health = SensorHealthMonitor().assess_mission(mission, t, components)
    reliability = ReliabilityScorer.from_file().assess(health)
    return PerceptionObservation(t, mission, components, health, reliability=reliability, stream_epochs=(('rgb',epoch),))


def assessment(report, name): return next(a for a in report.assessments if a.task == name)


class FusionTests(unittest.TestCase):
    def test_success_empty_and_missing_modalities(self):
        engine = FusionEngine()
        obs = item()
        person = assessment(engine.assess(obs), 'person')
        self.assertAlmostEqual(person.support, .8)
        self.assertEqual(person.coverage, 1.)
        self.assertEqual(person.contributions[0].evidence.model_provenance['model'], 'demo')
        fire = assessment(engine.assess(item(2, detections=False)), 'fire')
        self.assertIsNone(fire.support)
        self.assertEqual(fire.coverage, .5)
        self.assertIn('incomplete_coverage', fire.uncertainty)

    def test_multiple_boxes_order_independent_and_history_deduplicated(self):
        low = Detection(0,'person',.3,(1.,1.,5.,5.),'rgb',1.,{'model':'demo'})
        high = Detection(0,'person',.9,(10.,10.,20.,20.),'rgb',1.,{'model':'demo'})
        for detections in ((low, high), (high, low)):
            with self.subTest(detections=detections):
                obs = item()
                obs.components['person'] = replace(obs.components['person'], evidence=DetectionResult('success',detections))
                engine = FusionEngine()
                result = assessment(engine.assess(obs),'person')
                self.assertAlmostEqual(result.support, .9)
                self.assertEqual({c.evidence.bbox_xyxy for c in result.contributions},{low.bbox_xyxy, high.bbox_xyxy})
                self.assertEqual(len(engine.history),2)
                repeat = assessment(engine.assess(obs),'person')
                self.assertEqual(len(engine.history),2)
                self.assertTrue(all(c.cached for c in repeat.contributions))

    def test_capacity_does_not_discard_strongest_based_on_order(self):
        cfg=json.loads(Path('config/fusion.json').read_text(encoding='utf-8')); cfg['cache_capacity']=2
        f=tempfile.NamedTemporaryFile(mode='w',suffix='.json',delete=False)
        json.dump(cfg,f); f.close(); self.addCleanup(Path(f.name).unlink,missing_ok=True)
        detections = [Detection(0,'person',score,(float(i),0.,float(i+1),2.),'rgb',1.,{'model':'demo'})
                      for i,score in enumerate((.9,.2,.3))]
        for ordered in (detections, list(reversed(detections))):
            obs=item(); obs.components['person']=replace(obs.components['person'],evidence=DetectionResult('success',tuple(ordered)))
            result=assessment(FusionEngine(f.name).assess(obs),'person')
            self.assertAlmostEqual(result.support,.9)
            self.assertEqual(len(result.contributions),2)

    def test_empty_success_coverage_decays_and_expires_on_skips(self):
        engine = FusionEngine()
        first = assessment(engine.assess(item(1., detections=False)), 'person')
        self.assertIsNone(first.support)
        self.assertEqual(first.coverage,1.)
        skipped = assessment(engine.assess(item(1.5,status='skipped')), 'person')
        self.assertIsNone(skipped.support)
        self.assertAlmostEqual(skipped.coverage,.75)
        repeated = assessment(engine.assess(item(2.,status='repeated')), 'person')
        self.assertAlmostEqual(repeated.coverage,.5)
        expired = assessment(engine.assess(item(3.,status='skipped')), 'person')
        self.assertEqual(expired.coverage,0.)

    def test_sensor_replacement_and_bad_input_identity_clear_execution(self):
        engine = FusionEngine(); engine.assess(item(1.))
        obs = item(1.5,status='skipped')
        frames = obs.mission.environment.video.frames
        frames['rgb'] = replace(frames['rgb'], sensor_id='replacement')
        health = SensorHealthMonitor().assess_mission(obs.mission, 1.5, obs.components)
        obs = replace(obs, health=health, reliability=ReliabilityScorer.from_file().assess(health))
        result = assessment(engine.assess(obs), 'person')
        self.assertIsNone(result.support)
        self.assertEqual(result.coverage,0.)
        obs = item()
        obs.components['person'] = replace(obs.components['person'], measurement_id='wrong')
        result = assessment(FusionEngine().assess(obs), 'person')
        self.assertEqual(result.coverage,0.)
        self.assertIsNone(result.support)
        for changes in ({'source_timestamp_seconds': .5}, {'content_revision': 'wrong'}):
            obs = item()
            obs.components['person'] = replace(obs.components['person'], **changes)
            result = assessment(FusionEngine().assess(obs), 'person')
            self.assertEqual(result.coverage,0.)
            self.assertIsNone(result.support)

    def test_skip_cache_age_duplicate_and_error_invalidation(self):
        engine = FusionEngine()
        first = item(1)
        engine.assess(first)
        history_len = len(engine.history)
        repeat = assessment(engine.assess(first), 'person')
        self.assertTrue(repeat.contributions[0].cached)
        self.assertEqual(len(engine.history), history_len)
        second = item(1.5, status='skipped')
        a = assessment(engine.assess(second), 'person')
        self.assertTrue(a.contributions[0].cached)
        self.assertAlmostEqual(a.support, .8 * .75)
        failed = item(2, status='error')
        a = assessment(engine.assess(failed), 'person')
        self.assertIsNone(a.support)
        self.assertEqual(a.coverage, 0.)

    def test_detector_status_cache_policy(self):
        for status in ('skipped','repeated','pending'):
            with self.subTest(status=status):
                engine=FusionEngine(); engine.assess(item(1))
                result=assessment(engine.assess(item(1.5,status=status)),'person')
                self.assertTrue(result.contributions[0].cached)
        for status in ('unavailable','stale','invalid','failed','error','superseded'):
            with self.subTest(status=status):
                engine=FusionEngine(); engine.assess(item(1))
                result=assessment(engine.assess(item(1.5,status=status)),'person')
                self.assertIsNone(result.support)
                self.assertFalse(result.contributions)

    def test_black_frame_revision_and_epoch_invalidate(self):
        engine = FusionEngine()
        engine.assess(item(1))
        a = assessment(engine.assess(item(1, status='skipped', revision='black', image=np.zeros((32,32,3),dtype=np.uint8))), 'person')
        self.assertIsNone(a.support)
        self.assertEqual(a.coverage, 0.)
        engine = FusionEngine()
        engine.assess(item(1))
        a = assessment(engine.assess(item(1.5, status='skipped', epoch=1)), 'person')
        self.assertIsNone(a.support)
        self.assertEqual(len(engine.history), 1)

    def test_black_frame_prediction_never_reappears_after_recovery(self):
        engine = FusionEngine()
        engine.assess(item(1))
        bad = item(1.5, status='success', revision='black', image=np.zeros((32,32,3),dtype=np.uint8))
        self.assertIsNone(assessment(engine.assess(bad), 'person').support)
        recovered = item(1.75, status='skipped', revision='')
        self.assertIsNone(assessment(engine.assess(recovered), 'person').support)
        self.assertEqual(assessment(engine.assess(recovered), 'person').coverage, 0.)

    def test_unusable_success_never_becomes_cached_execution_after_recovery(self):
        engine=FusionEngine()
        black=item(1.,status='success',image=np.zeros((32,32,3),dtype=np.uint8))
        self.assertEqual(assessment(engine.assess(black),'person').coverage,0.)
        self.assertNotIn('person',engine.execution_cache)
        recovered=item(1.5,status='skipped')
        result=assessment(engine.assess(recovered),'person')
        self.assertEqual(result.coverage,0.)
        self.assertIsNone(result.support)
        fresh=item(2.,status='success')
        self.assertGreater(assessment(engine.assess(fresh),'person').coverage,0.)

    def test_failure_epoch_rejects_old_success_until_fresh_input(self):
        engine=FusionEngine()
        engine.assess(item(1.))
        recovered=item(1.5,status='success',epoch=1)
        recovered.components['person']=replace(recovered.components['person'],source_timestamp_seconds=1.,measurement_id='rgb|10|1.0')
        result=assessment(engine.assess(recovered),'person')
        self.assertEqual(result.coverage,0.)
        self.assertIsNone(result.support)
        result=assessment(engine.assess(item(2.,status='success',epoch=1)),'person')
        self.assertEqual(result.coverage,1.)

    def test_thermal_palette_and_informationless_gate(self):
        obs = item()
        candidate = SimpleNamespace()
        obs.components['thermal'] = ComponentResult('success', 1., evidence=SimpleNamespace(method='unverified',candidates=(candidate,)), measurement_id='thermal|10|1.0',content_revision='')
        unverified = assessment(FusionEngine().assess(obs),'thermal_hazard')
        self.assertIsNone(unverified.support)
        self.assertEqual(unverified.coverage, 0.)
        obs.components['thermal'] = ComponentResult('success', 1., evidence=SimpleNamespace(method='ordered_lut',candidates=(candidate,),provenance='test'), measurement_id='thermal|10|1.0',content_revision='')
        self.assertEqual(assessment(FusionEngine().assess(obs),'thermal_hazard').support, 1.)
        black = item(image=np.ones((32,32,3),dtype=np.uint8))
        black.mission.environment.video.frames['thermal'] = replace(black.mission.environment.video.frames['thermal'], frame=np.zeros((32,32,3),dtype=np.uint8))
        health = SensorHealthMonitor().assess_mission(black.mission, 1., black.components)
        black = replace(black, health=health, reliability=ReliabilityScorer.from_file().assess(health))
        black.components['thermal'] = obs.components['thermal']
        a = assessment(FusionEngine().assess(black),'thermal_hazard')
        self.assertIsNone(a.support)
        self.assertEqual(a.coverage, 0.)

    def test_comparable_conflict_and_noncomparable(self):
        obs = item(detections=False)
        def ev(polarity, scope, sensor='rgb'):
            return Evidence('person',sensor,'rgb','person',1.,.7,polarity,'rgb|10|1.0',semantic='person',spatial_scope=scope,model_provenance={'model':'test'},sensor_provenance={})
        a = assessment(FusionEngine().assess(obs,[ev(EvidencePolarity.POSITIVE,'region'),ev(EvidencePolarity.NEGATIVE,'region')]),'person')
        self.assertTrue(a.disagreement)
        self.assertIn('comparable_evidence_conflict', a.uncertainty)
        a = assessment(FusionEngine().assess(obs,[ev(EvidencePolarity.POSITIVE,'a'),ev(EvidencePolarity.NEGATIVE,'b')]),'person')
        self.assertFalse(a.disagreement)

    def test_all_unavailable_and_wrapper(self):
        obs = item()
        obs = replace(obs, reliability=None)
        class Source:
            def __init__(self): self.items=iter((obs,None)); self.closed=False
            def read(self): return next(self.items)
            def close(self): self.closed=True
        source=Source()
        with FusionPipeline(source) as pipeline:
            fused=pipeline.read()
            self.assertTrue(all(a.support is None and a.coverage == 0 for a in fused.fusion.assessments))
            self.assertIsNone(pipeline.read())
        self.assertTrue(source.closed)

    def test_outdated_health_and_reliability_cannot_supply_current_support(self):
        old = item(1)
        current = item(1.5)
        current = replace(current, health=old.health, reliability=old.reliability)
        person = assessment(FusionEngine().assess(current), 'person')
        self.assertIsNone(person.support)
        self.assertEqual(person.coverage, 0.)

    def test_gas_metric_independence_and_measured_values(self):
        obs = item()
        gas = replace(obs.mission.environment.gas, measurements={'co_ppm':float('nan'), 'h2s_ppm':10., 'oxygen_percent':21.})
        env = replace(obs.mission.environment, gas=gas)
        mission = replace(obs.mission, environment=env)
        detector = EnvironmentDetector()
        detected = detector.process(env)
        components = dict(obs.components)
        components['environment'] = ComponentResult('success', evidence=detected)
        components['environment_gas'] = ComponentResult('partial', 1., evidence={k:v for k,v in detected.metrics.items() if k != 'temperature_c'})
        health = SensorHealthMonitor().assess_mission(mission, 1., components)
        obs = replace(obs, mission=mission, components=components, health=health, reliability=ReliabilityScorer.from_file().assess(health))
        fused = FusionEngine().assess(obs)
        self.assertIsNone(assessment(fused, 'gas_co').support)
        h2s = assessment(fused, 'gas_h2s')
        self.assertEqual(h2s.support, 1.)
        self.assertEqual(h2s.measurements[0].measurement, 10.)
        oxygen = assessment(fused, 'gas_oxygen')
        self.assertEqual(oxygen.measurements[0].measurement, 21.)
        self.assertIsNone(oxygen.support)
        self.assertIn('unknown_health_factors', oxygen.uncertainty)
        self.assertIn('uncalibrated_support', h2s.uncertainty)

    def test_invalid_metric_cannot_gain_cached_execution_coverage_on_recovery(self):
        obs=item(1.)
        gas=replace(obs.mission.environment.gas,measurements={'co_ppm':float('nan'),'h2s_ppm':10.,'oxygen_percent':21.})
        env=replace(obs.mission.environment,gas=gas); mission=replace(obs.mission,environment=env)
        result=EnvironmentDetector().process(env)
        components=dict(obs.components)
        components['environment']=ComponentResult('success',evidence=result)
        components['environment_gas']=ComponentResult('partial',1.,evidence={k:result.metrics[k] for k in ('co_ppm','h2s_ppm','oxygen_percent')})
        health=SensorHealthMonitor().assess_mission(mission,1.,components)
        obs=replace(obs,mission=mission,components=components,health=health,reliability=ReliabilityScorer.from_file().assess(health))
        engine=FusionEngine(); engine.assess(obs)
        recovered=item(1.5)
        recovered.components['environment']=ComponentResult('skipped')
        recovered.components['environment_gas']=ComponentResult('skipped')
        health=SensorHealthMonitor().assess_mission(recovered.mission,1.5,recovered.components)
        recovered=replace(recovered,health=health,reliability=ReliabilityScorer.from_file().assess(health))
        report=engine.assess(recovered)
        self.assertEqual(assessment(report,'gas_co').coverage,0.)
        self.assertAlmostEqual(assessment(report,'gas_h2s').coverage,.75)

    def test_invalid_environment_value_is_only_historical(self):
        obs = item()
        gas = replace(obs.mission.environment.gas, measurements={'co_ppm':1000001., 'h2s_ppm':10., 'oxygen_percent':21.})
        env = replace(obs.mission.environment, gas=gas)
        mission = replace(obs.mission, environment=env)
        detected = EnvironmentDetector().process(env)
        components = dict(obs.components)
        components['environment'] = ComponentResult('success', evidence=detected)
        components['environment_gas'] = ComponentResult('partial', 1., evidence={k:v for k,v in detected.metrics.items() if k != 'temperature_c'})
        health = SensorHealthMonitor().assess_mission(mission, 1., components)
        obs = replace(obs, mission=mission, components=components, health=health, reliability=ReliabilityScorer.from_file().assess(health))
        result = assessment(FusionEngine().assess(obs), 'gas_co')
        self.assertFalse(result.measurements)
        self.assertEqual(result.historical_measurements[0].measurement,1000001.)
        self.assertEqual(result.historical_measurements[0].measurement_status,'invalid')
        self.assertEqual(result.historical_measurements[0].measurement_age_seconds,0.)
        self.assertFalse(result.contributions[0].eligible)

    def test_old_environment_evidence_not_current_after_new_reading(self):
        obs = item(2.)
        metric = SimpleNamespace(timestamp_seconds=1., measurement=10., state='current', triggered_rules=('rule',),
                                 sensor_id='gas', units='ppm', provenance={})
        components = dict(obs.components)
        components['environment'] = ComponentResult('success', evidence=SimpleNamespace(metrics={}))
        components['environment_gas'] = ComponentResult('current', 1., evidence={'h2s_ppm':metric})
        health = SensorHealthMonitor().assess_mission(obs.mission, 2., components)
        obs = replace(obs,components=components,health=health,reliability=ReliabilityScorer.from_file().assess(health))
        result = assessment(FusionEngine().assess(obs),'gas_h2s')
        self.assertIsNone(result.support)
        self.assertFalse(result.measurements)
        self.assertEqual(result.historical_measurements[0].measurement_age_seconds,1.)

    def test_stale_gas_value_is_historical_with_age(self):
        obs = item(2.)
        reading = replace(obs.mission.environment.gas, timestamp_seconds=1., measurements={'co_ppm':1.,'h2s_ppm':10.,'oxygen_percent':21.})
        env = replace(obs.mission.environment, gas=reading, gas_state='stale', gas_age_seconds=1.)
        mission = replace(obs.mission, environment=env)
        detected = EnvironmentDetector().process(env)
        components = dict(obs.components)
        components['environment'] = ComponentResult('success',evidence=detected)
        components['environment_gas'] = ComponentResult('stale',1.,evidence={k:v for k,v in detected.metrics.items() if k != 'temperature_c'})
        health = SensorHealthMonitor().assess_mission(mission,2.,components)
        obs = replace(obs,mission=mission,components=components,health=health,reliability=ReliabilityScorer.from_file().assess(health))
        result = assessment(FusionEngine().assess(obs),'gas_h2s')
        self.assertFalse(result.measurements)
        self.assertIsNone(result.support)
        self.assertEqual((result.historical_measurements[0].measurement_status,result.historical_measurements[0].measurement_age_seconds),('stale',1.))

    def test_untrusted_extra_evidence_cannot_forge_prediction(self):
        obs = item(detections=False)
        good = Evidence('person','rgb','rgb','person',1.,.8,EvidencePolarity.POSITIVE,'rgb|10|1.0',
                        semantic='person',model_provenance={'model':'test'},sensor_provenance={})
        forged = (replace(good, detector='ast'),replace(good, sensor_id='other'),replace(good, measurement_id='wrong'),
                  replace(good, content_revision='wrong'),replace(good, source_timestamp_seconds=.5),
                  replace(good, source_timestamp_seconds=True),replace(good, polarity='positive'),replace(good, model_provenance=None),replace(good, semantic='fire'))
        engine=FusionEngine()
        result=assessment(engine.assess(obs,forged),'person')
        self.assertIsNone(result.support)
        self.assertEqual(len(engine.history),0)

    def test_inferred_candidate_cannot_shadow_observed_before_dedup(self):
        obs=item()
        inferred=Evidence('person','rgb','rgb','person',1.,.99,EvidencePolarity.POSITIVE,'rgb|10|1.0',
            semantic='person',model_provenance={'model':'test'},sensor_provenance={},origin='inferred',
            detection_id='0:1,1,10,10',bbox_xyxy=(1.,1.,10.,10.))
        result=assessment(FusionEngine().assess(obs,[inferred]),'person')
        self.assertAlmostEqual(result.support,.8)
        self.assertEqual(len(result.contributions),1)
        self.assertEqual(result.contributions[0].evidence.origin,'observed')

    def test_audio_models_share_single_modality_support(self):
        obs = item()
        def match(model, score):
            return SimpleNamespace(category='fire_crackle',model=model,score=score,mission_window_end_seconds=1.,window_id=model,
                model_sha256='digest',label='Fire',provenance={'source':'simulated'})
        obs.components['acoustic'] = ComponentResult('success', evidence=SimpleNamespace(matches=(match('yamnet',.8),match('ast',.6))))
        obs.components['yamnet'] = ComponentResult('success', 1., evidence=SimpleNamespace(window_id='yamnet',mission_end_seconds=1.,source_start_seconds=0.,source_end_seconds=1.), measurement_id='yamnet',content_revision='',source_start_timestamp_seconds=0.)
        obs.components['ast'] = ComponentResult('success', 1., evidence=SimpleNamespace(window_id='ast',mission_end_seconds=1.,source_start_seconds=0.,source_end_seconds=1.), measurement_id='ast',content_revision='',source_start_timestamp_seconds=0.)
        health = SensorHealthMonitor().assess_mission(obs.mission, 1., obs.components)
        obs = replace(obs, health=health, reliability=ReliabilityScorer.from_file().assess(health))
        fire = assessment(FusionEngine().assess(obs), 'fire')
        self.assertEqual(len(fire.contributions), 2)
        self.assertAlmostEqual(fire.support, .4)
        self.assertEqual(fire.contributions[0].evidence.sensor_provenance['source'], 'simulated')

    def test_changed_revision_same_measurement_does_not_reuse_prediction(self):
        engine = FusionEngine()
        engine.assess(item(1))
        changed = item(1, status='skipped', revision='new-content')
        result = assessment(engine.assess(changed), 'person')
        self.assertIsNone(result.support)
        self.assertEqual(len(engine.history), 1)

    def test_integration_injected_blackout_invalidates_cached_detection(self):
        class Frames:
            def __init__(self): self.items=iter([make_mission(1),make_mission(2),make_mission(3),make_mission(4)])
            def read(self): return next(self.items, None)
            def close(self): pass
        class Person:
            def infer(self, frame):
                d = Detection(0,'person',.8,(1,1,3,3),frame.sensor_id,frame.timestamp_seconds,{})
                return DetectionResult('success',(d,))
        class Detector:
            def infer(self, frame): return DetectionResult('unavailable' if frame is None else 'success')
            def process(self, value): return SimpleNamespace(status='success',metrics={})
        cfg={'schema_version':1,'enabled':{'person':True,'fire':True,'thermal':True,'environment':True,'acoustic':False,'speech':False},
             'rates_hz':{'person':5,'fire':2,'thermal':5,'yamnet':2,'ast':1},'speech_context_seconds':5,'speech_max_result_age_seconds':2}
        f=tempfile.NamedTemporaryFile(mode='w',suffix='.json',delete=False)
        json.dump(cfg,f); f.close(); self.addCleanup(Path(f.name).unlink,missing_ok=True)
        injector=FailureInjector([FailureInterval('rgb',FailureMode.BLACKOUT,2,3)])
        detectors={'person':Person(),'fire':Detector(),'thermal':Detector(),'environment':Detector()}
        with FusionPipeline(PerceptionPipeline(Frames(),f.name,detectors=detectors,failure_injector=injector)) as pipeline:
            first = assessment(pipeline.read().fusion,'person')
            self.assertIsNotNone(first.support)
            during = assessment(pipeline.read().fusion,'person')
            self.assertIsNone(during.support)
            self.assertEqual(during.coverage,0.)
            restored = assessment(pipeline.read().fusion,'person')
            self.assertIsNone(restored.support)  # conservative transition barrier
            self.assertIsNotNone(assessment(pipeline.read().fusion,'person').support)


if __name__ == '__main__': unittest.main()
