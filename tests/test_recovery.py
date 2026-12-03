import unittest
from dataclasses import replace

from src.fusion import (FusionEngine, FusedObservation, InformationKind, MissingSensorEngine,
                        MissingSensorObservation, PredictionCalibrator, FusionPipeline, MissingSensorPipeline, RecalibrationPipeline)
from src.sensor_health import RecoveryMonitor, RecoveryState, RecoveryPipeline
from tests.test_missing_sensor import Source, values, rec
from tests.test_missing_sensor import inject_contribution, inf
from tests.test_fusion import item as visual_item, assessment


def row(report, modality, metric=None):
    return next(x for x in report.observations if x.modality == modality and x.metric == metric)


def adjusted(monitor, perception):
    reliability,report=monitor.assess(perception)
    return replace(perception,reliability=reliability,recovery=report),report


class RecoveryTests(unittest.TestCase):
    def test_missing_report_keeps_invalid_measurement_watermark(self):
        from src.sensor_health import Eligibility
        for missing_kind in ('entire', 'metric'):
            with self.subTest(missing_kind=missing_kind):
                source=Source(); monitor=RecoveryMonitor()
                adjusted(monitor,source.make(1,values()).perception)
                invalid=values(); invalid['co_ppm']=float('nan')
                adjusted(monitor,source.make(2,invalid).perception)
                missing=source.make(2.5,values(),stamp=2).perception
                if missing_kind == 'entire':
                    missing=replace(missing,reliability=None)
                else:
                    missing=replace(missing,reliability=replace(missing.reliability,observations=tuple(
                        r for r in missing.reliability.observations if not (r.modality=='gas' and r.metric=='co_ppm'))))
                adjusted(monitor,missing)
                p,report=adjusted(monitor,source.make(3,values(),stamp=2).perception)
                self.assertEqual(row(report,'gas','co_ppm').distinct_samples,0)
                co=next(r for r in p.reliability.observations if r.modality=='gas' and r.metric=='co_ppm')
                self.assertEqual(co.eligibility,Eligibility.INELIGIBLE)
                _,report=adjusted(monitor,source.make(4,values()).perception)
                self.assertEqual(row(report,'gas','co_ppm').distinct_samples,1)

    def test_measurement_seen_without_reliability_is_not_a_recovery_sample(self):
        for missing_kind in ('entire', 'metric'):
            with self.subTest(missing_kind=missing_kind):
                source=Source(); monitor=RecoveryMonitor()
                adjusted(monitor,source.make(1,values()).perception)
                missing=source.make(2,values()).perception
                if missing_kind == 'entire':
                    missing=replace(missing,reliability=None)
                else:
                    missing=replace(missing,reliability=replace(missing.reliability,observations=tuple(
                        r for r in missing.reliability.observations if not (r.modality=='gas' and r.metric=='co_ppm'))))
                adjusted(monitor,missing)
                _,report=adjusted(monitor,source.make(2.5,values(),stamp=2).perception)
                self.assertEqual(row(report,'gas','co_ppm').distinct_samples,0)

    def test_progress_requires_new_samples_and_failure_resets(self):
        source=Source(); monitor=RecoveryMonitor()
        p,report=adjusted(monitor,source.make(1,values()).perception)
        self.assertEqual(row(report,'gas','co_ppm').state,RecoveryState.NORMAL)
        p,report=adjusted(monitor,source.make(2).perception)
        self.assertEqual(row(report,'gas','co_ppm').effective_reliability,0.)
        self.assertEqual(row(report,'gas','co_ppm').state,RecoveryState.UNAVAILABLE)
        p,report=adjusted(monitor,source.make(3,values(),stamp=1).perception)
        self.assertEqual(row(report,'gas','co_ppm').distinct_samples,0)
        from src.sensor_health import Eligibility
        rel=next(x for x in p.reliability.observations if x.modality=='gas' and x.metric=='co_ppm')
        self.assertEqual(rel.eligibility,Eligibility.INELIGIBLE)
        p,report=adjusted(monitor,source.make(4,values()).perception)
        self.assertEqual(row(report,'gas','co_ppm').recovery_factor,0.)
        p,report=adjusted(monitor,source.make(4.5,values(),stamp=4).perception)
        self.assertEqual(row(report,'gas','co_ppm').distinct_samples,1)
        p,report=adjusted(monitor,source.make(5,values()).perception)
        self.assertEqual(row(report,'gas','co_ppm').recovery_factor,.5)
        p,report=adjusted(monitor,source.make(6,values()).perception)
        self.assertEqual(row(report,'gas','co_ppm').state,RecoveryState.RESTORED)
        self.assertEqual(row(report,'gas','co_ppm').recovery_factor,1.)
        p,report=adjusted(monitor,source.make(7).perception)
        self.assertEqual(row(report,'gas','co_ppm').state,RecoveryState.UNAVAILABLE)
        self.assertEqual(row(report,'gas','co_ppm').effective_reliability,0.)

    def test_independent_gas_metrics_and_shared_outage(self):
        source=Source(); monitor=RecoveryMonitor()
        adjusted(monitor,source.make(1,values()).perception)
        bad=values(); bad['co_ppm']=float('nan')
        _,report=adjusted(monitor,source.make(2,bad).perception)
        self.assertEqual(row(report,'gas','co_ppm').state,RecoveryState.UNAVAILABLE)
        self.assertEqual(row(report,'gas','h2s_ppm').state,RecoveryState.NORMAL)
        _,report=adjusted(monitor,source.make(3,values()).perception)
        self.assertEqual(row(report,'gas','co_ppm').state,RecoveryState.RECOVERING)
        self.assertEqual(row(report,'gas','h2s_ppm').state,RecoveryState.NORMAL)
        _,report=adjusted(monitor,source.make(4).perception)
        for metric in ('co_ppm','h2s_ppm','oxygen_percent'):
            self.assertEqual(row(report,'gas',metric).state,RecoveryState.UNAVAILABLE)

    def test_stale_and_renewed_failure_immediately_reset_progress(self):
        source=Source(); monitor=RecoveryMonitor()
        adjusted(monitor,source.make(1,values()).perception)
        _,report=adjusted(monitor,source.make(2,values(),state='stale',stamp=1).perception)
        self.assertEqual(row(report,'gas','co_ppm').effective_reliability,0.)
        _,report=adjusted(monitor,source.make(3,values()).perception)
        self.assertEqual(row(report,'gas','co_ppm').distinct_samples,1)
        _,report=adjusted(monitor,source.make(4).perception)
        self.assertEqual(row(report,'gas','co_ppm').state,RecoveryState.UNAVAILABLE)
        _,report=adjusted(monitor,source.make(5,values()).perception)
        self.assertEqual(row(report,'gas','co_ppm').distinct_samples,1)
        self.assertEqual(row(report,'gas','co_ppm').recovery_factor,0.)

    def test_long_gap_breaks_sustained_recovery(self):
        source=Source(); monitor=RecoveryMonitor()
        adjusted(monitor,source.make(1,values()).perception)
        adjusted(monitor,source.make(2).perception)
        adjusted(monitor,source.make(3,values()).perception)
        _,report=adjusted(monitor,source.make(10,values()).perception)
        self.assertEqual(row(report,'gas','co_ppm').distinct_samples,1)
        self.assertEqual(row(report,'gas','co_ppm').recovery_factor,0.)
        self.assertIn('recovery_gap_reset',row(report,'gas','co_ppm').reasons)

    def test_sensor_replacement_and_content_revision_are_not_samples(self):
        monitor=RecoveryMonitor()
        p=visual_item(1.)
        _,report=adjusted(monitor,p)
        revised=visual_item(1.,revision='changed')
        _,report=adjusted(monitor,revised)
        self.assertEqual(row(report,'rgb').state,RecoveryState.NORMAL)
        p=visual_item(2.)
        frame=p.mission.environment.video.frames['rgb']
        p.mission.environment.video.frames['rgb']=replace(frame,sensor_id='new-camera')
        from src.sensor_health import SensorHealthMonitor, ReliabilityScorer
        h=SensorHealthMonitor().assess_mission(p.mission,2.,p.components)
        p=replace(p,health=h,reliability=ReliabilityScorer.from_file().assess(h))
        _,report=adjusted(monitor,p)
        self.assertEqual(row(report,'rgb').state,RecoveryState.RECOVERING)
        self.assertEqual(row(report,'rgb').sensor_id,'new-camera')

    def test_mismatched_source_identity_is_not_eligible(self):
        p=visual_item(1.)
        frame=p.mission.environment.video.frames['rgb']
        p.mission.environment.video.frames['rgb']=replace(frame,sensor_id='other')
        adjusted_p,report=adjusted(RecoveryMonitor(),p)
        self.assertEqual(row(report,'rgb').state,RecoveryState.UNAVAILABLE)
        self.assertEqual(row(report,'rgb').effective_reliability,0.)

    def test_content_revision_during_recovery_does_not_advance(self):
        monitor=RecoveryMonitor()
        adjusted(monitor,visual_item(1.))
        missing=visual_item(2.,status='unavailable')
        missing.mission.environment.video.frames['rgb']=None
        from src.sensor_health import SensorHealthMonitor, ReliabilityScorer
        health=SensorHealthMonitor().assess_mission(missing.mission,2.,missing.components)
        missing=replace(missing,health=health,reliability=ReliabilityScorer.from_file().assess(health))
        adjusted(monitor,missing)
        _,first=adjusted(monitor,visual_item(3.))
        _,revised=adjusted(monitor,visual_item(3.,revision='new-revision'))
        self.assertEqual(row(first,'rgb').distinct_samples,1)
        self.assertEqual(row(revised,'rgb').distinct_samples,1)
        self.assertEqual(row(revised,'rgb').healthy_seconds,0.)

    def test_degraded_signal_breaks_continuous_recovery_without_sensor_failure(self):
        import numpy as np
        monitor=RecoveryMonitor(); adjusted(monitor,visual_item(1.))
        missing=visual_item(2.,status='unavailable')
        missing.mission.environment.video.frames['rgb']=None
        from src.sensor_health import SensorHealthMonitor, ReliabilityScorer
        health=SensorHealthMonitor().assess_mission(missing.mission,2.,missing.components)
        adjusted(monitor,replace(missing,health=health,reliability=ReliabilityScorer.from_file().assess(health)))
        _,first=adjusted(monitor,visual_item(3.))
        self.assertEqual(row(first,'rgb').distinct_samples,1)
        _,unstable=adjusted(monitor,visual_item(3.5,image=np.zeros((32,32,3),dtype=np.uint8)))
        self.assertEqual(row(unstable,'rgb').state,RecoveryState.RECOVERING)
        self.assertEqual(row(unstable,'rgb').distinct_samples,0)
        self.assertIn('signal_quality_not_healthy',row(unstable,'rgb').reasons)
        _,again=adjusted(monitor,visual_item(4.))
        self.assertEqual(row(again,'rgb').distinct_samples,1)

    def test_audio_sampling_cadence_uses_one_microphone(self):
        monitor=RecoveryMonitor()
        adjusted(monitor,visual_item(1.))
        missing=visual_item(2.)
        missing=replace(missing,mission=replace(missing.mission,audio=None,audio_state='unavailable',audio_age_seconds=None))
        from src.sensor_health import SensorHealthMonitor, ReliabilityScorer
        h=SensorHealthMonitor().assess_mission(missing.mission,2.,missing.components)
        missing=replace(missing,health=h,reliability=ReliabilityScorer.from_file().assess(h))
        _,state=adjusted(monitor,missing)
        self.assertEqual(row(state,'audio').state,RecoveryState.UNAVAILABLE)
        factors=[]
        for t in (3.,3.5,4.):
            _,state=adjusted(monitor,visual_item(t))
            factors.append(row(state,'audio').recovery_factor)
            self.assertEqual(len([x for x in state.observations if x.modality=='audio']),1)
        self.assertEqual(factors,[0.,.5,1.])

    def test_fusion_uses_effective_weight_and_clears_old_evidence(self):
        monitor=RecoveryMonitor(); engine=FusionEngine()
        p,_=adjusted(monitor,visual_item(1.))
        self.assertGreater(assessment(engine.assess(p),'person').support,0.)
        unavailable=visual_item(2.,status='unavailable')
        unavailable.mission.environment.video.frames['rgb']=None
        from src.sensor_health import SensorHealthMonitor, ReliabilityScorer
        health=SensorHealthMonitor().assess_mission(unavailable.mission,2.,unavailable.components)
        unavailable=replace(unavailable,health=health,reliability=ReliabilityScorer.from_file().assess(health))
        p,_=adjusted(monitor,unavailable)
        self.assertIsNone(assessment(engine.assess(p),'person').support)
        p,report=adjusted(monitor,visual_item(3.,status='skipped'))
        result=assessment(engine.assess(p),'person')
        self.assertIsNone(result.support)
        self.assertEqual(result.coverage,0.)
        self.assertEqual(row(report,'rgb').state,RecoveryState.RECOVERING)

    def test_retained_pre_failure_gas_cannot_reseed_fusion_cache(self):
        source=Source(); monitor=RecoveryMonitor(); fusion=FusionEngine()
        high=values(); high['h2s_ppm']=10.
        p,_=adjusted(monitor,source.make(1,high).perception)
        self.assertGreater(assessment(fusion.assess(p),'gas_h2s').support,0.)
        p,_=adjusted(monitor,source.make(2).perception)
        fusion.assess(p)
        p,report=adjusted(monitor,source.make(2.5,high,stamp=1).perception)
        result=assessment(fusion.assess(p),'gas_h2s')
        self.assertIsNone(result.support)
        self.assertEqual(result.coverage,0.)
        self.assertNotIn('environment_gas',fusion.execution_cache)
        self.assertEqual(row(report,'gas','h2s_ppm').distinct_samples,0)

    def test_observed_returning_reading_remains_visible_with_zero_factor(self):
        source=Source(); monitor=RecoveryMonitor(); fusion=FusionEngine(); missing=MissingSensorEngine()
        for t in (1,2,3):
            p,_=adjusted(monitor,source.make(t,values()).perception)
            missing.assess(FusedObservation(p,fusion.assess(p)))
        p,_=adjusted(monitor,source.make(4).perception)
        missing.assess(FusedObservation(p,fusion.assess(p)))
        p,report=adjusted(monitor,source.make(5,values()).perception)
        out=missing.assess(FusedObservation(p,fusion.assess(p)))
        self.assertEqual(row(report,'gas','co_ppm').recovery_factor,0.)
        self.assertEqual(rec(out,'co_ppm').kind,InformationKind.OBSERVED)

    def test_zero_effective_source_weight_does_not_create_cross_modal_inference(self):
        fused=Source().make(1)
        result=MissingSensorEngine().assess(inject_contribution(fused,'distress','scream',weight=0.))
        self.assertEqual(inf(result,'human_presence').kind,InformationKind.UNKNOWN)

    def test_modular_pipeline_chain_preserves_original_base_observation(self):
        source=Source(); observations=[source.make(t,values()).perception for t in (1,2,3)] + [source.make(4).perception]
        class Playback:
            def __init__(self): self.items=iter(observations); self.closed=False
            def read(self): return next(self.items,None)
            def close(self): self.closed=True
        playback=Playback()
        pipeline=RecalibrationPipeline(MissingSensorPipeline(FusionPipeline(RecoveryPipeline(playback))))
        with pipeline:
            result=[pipeline.read() for _ in range(4)]
        self.assertTrue(playback.closed)
        self.assertIsNotNone(result[-1].original.fused.perception.recovery)
        self.assertEqual(rec(result[-1].original.missing,'co_ppm').kind,InformationKind.INFERRED)
        self.assertIsNone(observations[0].recovery)

    def test_full_pipeline_matches_delayed_target_during_recovery(self):
        source=Source()
        items=[source.make(t,values()).perception for t in (1,2,3)]
        for t,actual in ((4,3.),(5,5.),(6,7.)):
            items.extend((source.make(t).perception,source.make(t+.5,values(actual),stamp=t).perception))
        class Playback:
            def __init__(self): self.items=iter(items)
            def read(self): return next(self.items,None)
            def close(self): pass
        pipeline=RecalibrationPipeline(MissingSensorPipeline(FusionPipeline(RecoveryPipeline(Playback()))))
        results=[pipeline.read() for _ in items]
        matches=[c for result in results for c in result.calibration.comparisons if c.prediction.metric=='co_ppm']
        self.assertEqual([(c.prediction.target_seconds,c.signed_error) for c in matches],[(4,2.),(5,2.),(6,2.)])
        for result in results[4::2]:
            self.assertEqual(row(result.original.fused.perception.recovery,'gas','co_ppm').state,RecoveryState.RECOVERING)
        stats=next(m for m in results[-1].calibration.metrics if m.metric=='co_ppm')
        self.assertEqual((stats.comparison_count,stats.mae,stats.rmse,stats.uncertainty_adjustment),(3,2.,2.,2.))

    def test_full_pipeline_ordinary_return_does_not_match_outage_target(self):
        source=Source()
        items=[source.make(t,values()).perception for t in (1,2,3)]
        items += [source.make(4).perception,source.make(5,values(3.)).perception]
        class Playback:
            def __init__(self): self.items=iter(items)
            def read(self): return next(self.items,None)
            def close(self): pass
        pipeline=RecalibrationPipeline(MissingSensorPipeline(FusionPipeline(RecoveryPipeline(Playback()))))
        results=[pipeline.read() for _ in items]
        self.assertEqual(rec(results[-2].original.missing,'co_ppm').kind,InformationKind.INFERRED)
        self.assertEqual(rec(results[-1].original.missing,'co_ppm').kind,InformationKind.OBSERVED)
        self.assertFalse(results[-1].calibration.comparisons)


class CalibrationTests(unittest.TestCase):
    def test_causal_matching_dedup_and_bounded_adjustment(self):
        source=Source(); missing=MissingSensorEngine(); calibrator=PredictionCalibrator()
        def step(t, vals=None, **kwargs):
            fused=source.make(t,vals,**kwargs)
            output=missing.assess(fused)
            return calibrator.assess(MissingSensorObservation(fused,output))
        for t in (1,2,3): step(t,values())
        snapshots=[]; original_ranges=[]
        for t,actual in ((4,3.),(5,5.),(6,7.)):
            issued=step(t)
            snapshots.append(rec(issued.original.missing,'co_ppm'))
            original_ranges.append(tuple(snapshots[-1].uncertainty_range))
            matched=step(t+.5,values(actual),stamp=t)
            co=[c for c in matched.calibration.comparisons if c.prediction.metric=='co_ppm']
            self.assertEqual(len(co),1)
            self.assertEqual(co[0].observed_timestamp_seconds,t)
            self.assertAlmostEqual(co[0].signed_error,actual-co[0].prediction.value)
            stats=next(s for s in matched.calibration.metrics if s.metric=='co_ppm')
            if t < 6: self.assertEqual(stats.uncertainty_adjustment,0.)
            duplicate=step(t+.6,values(actual),stamp=t)
            self.assertFalse(duplicate.calibration.comparisons)
        future=step(7)
        stats=next(s for s in future.calibration.metrics if s.metric=='co_ppm')
        self.assertEqual(stats.comparison_count,3)
        self.assertEqual((stats.mean_signed_error,stats.mae,stats.rmse,stats.uncertainty_adjustment),(2.,2.,2.,2.))
        old=rec(future.original.missing,'co_ppm')
        new=rec(future.adjusted,'co_ppm')
        self.assertLess(new.uncertainty_range[0],old.uncertainty_range[0])
        self.assertGreater(new.uncertainty_range[1],old.uncertainty_range[1])
        stored=calibrator.pending[('co_ppm',new.sensor_id,7)]
        self.assertEqual(stored.uncertainty_range,new.uncertainty_range)
        self.assertEqual(snapshots[0].uncertainty_range, original_ranges[0])
        calibrator.config['max_adjustment']['co_ppm']=.5
        bounded=step(8)
        stats=next(s for s in bounded.calibration.metrics if s.metric=='co_ppm')
        self.assertEqual(stats.uncertainty_adjustment,.5)

    def test_rejects_inconsistent_fusion_timestamp(self):
        source=Source(); engine=MissingSensorEngine(); calibrator=PredictionCalibrator()
        fused=source.make(1,values()); report=engine.assess(fused)
        inconsistent=replace(fused,fusion=replace(fused.fusion,timestamp_seconds=0.))
        with self.assertRaises(ValueError):
            calibrator.assess(MissingSensorObservation(inconsistent,report))

    def test_incompatible_target_and_replacement_do_not_match(self):
        source=Source(); engine=MissingSensorEngine(); calibrator=PredictionCalibrator()
        def step(t, v=None, **kw):
            fused=source.make(t,v,**kw); report=engine.assess(fused)
            return calibrator.assess(MissingSensorObservation(fused,report))
        for t in (1,2,3): step(t,values())
        step(4)
        result=step(5,values(),stamp=5)
        self.assertFalse(result.calibration.comparisons)

    def test_same_decision_time_observation_waits_for_later_comparison(self):
        source=Source(); engine=MissingSensorEngine(); calibrator=PredictionCalibrator()
        def step(t, data=None, **kwargs):
            fused=source.make(t,data,**kwargs)
            return calibrator.assess(MissingSensorObservation(fused,engine.assess(fused)))
        for t in (1,2,3): step(t,values())
        step(4)
        same=step(4,values(3.),stamp=4)
        self.assertFalse(same.calibration.comparisons)
        later=step(4.1,values(3.),stamp=4)
        self.assertTrue(any(c.prediction.metric=='co_ppm' for c in later.calibration.comparisons))

    def test_replacement_sensor_does_not_match_old_prediction(self):
        from src.sensor_health import HealthDomain
        source=Source(); engine=MissingSensorEngine(); calibrator=PredictionCalibrator()
        for t in (1,2,3):
            fused=source.make(t,values()); calibrator.assess(MissingSensorObservation(fused,engine.assess(fused)))
        fused=source.make(4); calibrator.assess(MissingSensorObservation(fused,engine.assess(fused)))
        fused=source.make(4.5,values(3.),stamp=4.)
        report=engine.assess(fused)
        env=fused.perception.mission.environment
        gas=replace(env.gas,sensor_id='replacement')
        perception=replace(fused.perception,mission=replace(fused.perception.mission,environment=replace(env,gas=gas)))
        rel=replace(perception.reliability,observations=tuple(replace(x,sensor_id='replacement') if x.domain==HealthDomain.PHYSICAL_SENSOR and x.modality=='gas' else x for x in perception.reliability.observations))
        perception=replace(perception,reliability=rel)
        altered=replace(report,reconstructions=tuple(replace(x,sensor_id='replacement') if x.metric in ('co_ppm','h2s_ppm','oxygen_percent') else x for x in report.reconstructions))
        result=calibrator.assess(MissingSensorObservation(replace(fused,perception=perception),altered))
        self.assertFalse(any(c.prediction.metric=='co_ppm' for c in result.calibration.comparisons))


if __name__ == '__main__': unittest.main()
