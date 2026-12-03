"""Synthetic causal holdout comparison; labels never enter reconstruction."""
from dataclasses import replace
import json
import math
from pathlib import Path
import statistics
import sys
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.acquisition.environment_pipeline import EnvironmentalObservation
from src.acquisition.mission_pipeline import MissionObservation
from src.acquisition.numeric_sensor import SensorReading
from src.acquisition.replay_engine import MultimodalObservation
from src.fusion import (Evidence, EvidencePolarity, EvidenceContribution, FusedObservation,
                        FusionEngine, MissingSensorEngine)
from src.perception.environment_detector import EnvironmentDetector
from src.perception.perception_pipeline import ComponentResult, PerceptionObservation
from src.sensor_health import SensorHealthMonitor, ReliabilityScorer


class SyntheticSource:
    def __init__(self):
        self.fusion=FusionEngine(); self.health=SensorHealthMonitor()
        self.detector=EnvironmentDetector(); self.scorer=ReliabilityScorer.from_file()
    def read(self, now, values, *, source_timestamp=None):
        stamp = now if source_timestamp is None else source_timestamp
        if values is None: gas=temp=None; state='unavailable'; age=None
        else:
            gas=SensorReading('gas',stamp,{k:values[k] for k in ('co_ppm','h2s_ppm','oxygen_percent')},{'source':'synthetic_holdout'})
            temp=SensorReading('temperature',stamp,{'temperature_c':values['temperature_c']},{'source':'synthetic_holdout'})
            state='current'; age=now-stamp
        env=EnvironmentalObservation(MultimodalObservation(now,{}),gas,temp,age,age,state,state)
        mission=MissionObservation(env,None,None,'unavailable',False)
        evidence=self.detector.process(env)
        components={'environment':ComponentResult('success',evidence=evidence),
                    'environment_gas':ComponentResult(state,stamp if gas else None,evidence={k:evidence.metrics[k] for k in ('co_ppm','h2s_ppm','oxygen_percent')}),
                    'environment_temperature':ComponentResult(state,stamp if temp else None,evidence={'temperature_c':evidence.metrics['temperature_c']})}
        health=self.health.assess_mission(mission,now,components)
        perception=PerceptionObservation(now,mission,components,health,reliability=self.scorer.assess(health))
        return FusedObservation(perception,self.fusion.assess(perception))


def synthetic_series(kind, seed):
    rng=np.random.default_rng(seed)
    axes={'co_ppm':(10.,.20,.55), 'h2s_ppm':(3.,.08,.20), 'oxygen_percent':(21.,-.015,.05), 'temperature_c':(22.,.12,.25)}
    output=[]
    for t in range(12):
        row={}
        for metric,(base,slope,noise) in axes.items():
            drift=0 if kind=='constant' else (slope*t if kind=='linear' else 0)
            variation=rng.normal(0, noise if kind=='noisy' else noise*.05)
            row[metric]=float(base+drift+variation)
        output.append(row)
    return output


def compare():
    results={(m,h,metric):[] for m in ('persistence','trend') for h in range(1,5) for metric in MissingSensorEngine.METRICS}
    totals={(m,h,metric):0 for m,h,metric in results}
    for kind in ('constant','linear','noisy'):
        for seed in range(4):
            rows=synthetic_series(kind,seed); source=SyntheticSource()
            engines={m:MissingSensorEngine(method=m) for m in ('persistence','trend')}
            for t,row in enumerate(rows,1):
                # The withheld values remain outside all perception/fusion inputs.
                fused=source.read(t,row if t<=8 else None)
                for method,engine in engines.items():
                    report=engine.assess(fused)
                    if t > 8:
                        h=t-8
                        for prediction in report.reconstructions:
                            key=(method,h,prediction.metric); totals[key]+=1
                            if prediction.value is not None and prediction.kind.value=='inferred':
                                results[key].append(prediction.value-row[prediction.metric])
    for method in ('persistence','trend'):
        for horizon in range(1,5):
            all_errors=[]; count=0
            for metric in MissingSensorEngine.METRICS:
                key=(method,horizon,metric); errors=results[key]; count+=totals[key]; all_errors+=errors
                mae=sum(abs(x) for x in errors)/len(errors) if errors else None
                rmse=math.sqrt(sum(x*x for x in errors)/len(errors)) if errors else None
                print(f'{method} metric={metric} horizon={horizon} n={len(errors)}/{totals[key]} mae={mae} rmse={rmse}')
            print(f'{method} horizon={horizon} availability={len(all_errors)}/{count} abstained={count-len(all_errors)}')
        for metric in MissingSensorEngine.METRICS:
            errors=[error for h in range(1,5) for error in results[(method,h,metric)]]
            print(f'{method} metric={metric} combined_horizons_mae={sum(abs(x) for x in errors)/len(errors)} rmse={math.sqrt(sum(x*x for x in errors)/len(errors))}')
    source=SyntheticSource(); engine=MissingSensorEngine(); rows=synthetic_series('noisy', 10)
    for t in range(1,9): engine.assess(source.read(t,rows[t-1]))
    fused=source.read(9,None); engine.assess(fused); samples=[]
    for _ in range(5000):
        start=time.perf_counter_ns(); engine.assess(fused); samples.append((time.perf_counter_ns()-start)/1e6)
    samples.sort()
    print('inference_only n=5000 median_ms={:.4f} p95_ms={:.4f} max_ms={:.4f}'.format(statistics.median(samples),samples[4749],samples[-1]))


def cross_modal():
    def run(semantic,task,target,model='synthetic',provenance=None,cue=None):
        now = float(cue['source_end_seconds']) if cue else 1.
        fused=SyntheticSource().read(now,None)
        ev=Evidence(task,'audio' if semantic in ('scream','phrase_cue','fire_crackle') else 'rgb',
            'audio' if semantic in ('scream','phrase_cue','fire_crackle') else 'rgb', 'speech' if semantic=='phrase_cue' else ('yamnet' if semantic in ('scream','fire_crackle') else 'fire'),
            now,None if cue else .8,EvidencePolarity.POSITIVE,cue['window_id'] if cue else 'demonstration',semantic=semantic,
            model_provenance={'model':model,'sha256':cue.get('model_sha256') if cue else None},sensor_provenance=provenance or {'source':'synthetic'})
        contribution=EvidenceContribution(ev,0.,1.,1.,1.,'success',True,False,1. if cue else .8,())
        assessments=tuple(replace(a,contributions=(contribution,)) if a.task==task else a for a in fused.fusion.assessments)
        report=MissingSensorEngine().assess(replace(fused,fusion=replace(fused.fusion,assessments=assessments)))
        result=next(x for x in report.inferences if x.target==target)
        return {'kind':result.kind.value,'support':result.support,'rule':result.rule_id}
    for semantic,task,target in (('scream','distress','human_presence'),('fire_crackle','fire','combustion_activity'),('fire','fire','thermal_hazard'),('smoke','smoke','combustion_environment')):
        print('synthetic_rule',semantic,run(semantic,task,target))
    staged=Path(__file__).resolve().parents[1]/'outputs/speech_perception/results.json'
    if staged.is_file():
        clips=json.loads(staged.read_text(encoding='utf-8')).get('clips',[])
        # Only detector results, never evaluation labels or intended text, are read.
        staged_results=[c['result'] for c in clips if c.get('kind')=='staged' and 'result' in c]
        cues=[r for r in staged_results if r.get('status')=='success' and r.get('possible_distress')]
        print('staged_speech', 'total=',len(staged_results), 'positive_cues=',len(cues), 'inferred=',sum(run('phrase_cue','distress','human_presence',model='whisper',provenance=dict(cue.get('provenance') or {}),cue=cue)['kind']=='inferred' for cue in cues), 'other_results=',len(staged_results)-len(cues), 'note=staged_not_independent_rescue_audio')
    else: print('staged_speech unavailable locally; synthetic rules still evaluated')


if __name__ == '__main__':
    compare(); cross_modal()
