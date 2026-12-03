"""Step 28: one perception pass shared by three causal fusion configurations."""
from collections import Counter, defaultdict
from dataclasses import replace
import argparse
import csv
import json
import hashlib
import math
from pathlib import Path
import statistics
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import numpy as np
import torch
from src.acquisition.failure_injection import FailureInjector, FailureInterval, FailureMode
from src.acquisition.mission_loader import build_pipeline
from src.fusion import FusionEngine, FusedObservation, MissingSensorEngine, MissingSensorObservation, PredictionCalibrator
from src.perception.perception_pipeline import PerceptionPipeline
from src.sensor_health import Eligibility, HealthAspect, HealthDomain, HealthState, RecoveryMonitor
from scripts.evaluate_acoustic_perception import process_memory
from scripts.evaluate_missing_sensor import SyntheticSource


# Half-open mission-time intervals. Labels are evaluator-only and never passed to fusion.
SCENARIOS=(('rgb_blackout','rgb','blackout',20,25),('rgb_disconnected','rgb','unavailable',30,35),
 ('audio_clipping','audio','clipping',45,50),('thermal_disconnected','thermal','unavailable',60,65),
 *(( 'complete_failure',m,'unavailable',80,85) for m in ('rgb','thermal','audio','gas','temperature')),
 ('gas_invalid','gas','invalid',100,105),('gas_disconnected','gas','unavailable',120,125),
 ('temperature_disconnected','temperature','unavailable',120,125),
 ('repeated_rgb_1','rgb','unavailable',140,143),('repeated_rgb_2','rgb','unavailable',145,148))


def timing(values):
    return None if not values else {'n':len(values),'median_ms':float(np.median(values)), 'p95_ms':float(np.percentile(values,95))}


def configuration():
    paths=('config/missions/fire_scene_01.json','config/perception_pipeline.json','config/fusion.json',
           'config/missing_sensor.json','config/recovery.json','config/sensor_health.json','config/sensor_reliability.json',
           'config/perception.json','config/fire_perception.json','config/thermal_perception.json',
           'config/environment_perception.json','config/audio_perception.json','config/ast_audio_perception.json',
           'config/acoustic_perception.json','config/speech_perception.json')
    return {path:{'sha256':hashlib.sha256((ROOT/path).read_bytes()).hexdigest(),
                  'settings':json.loads((ROOT/path).read_text(encoding='utf-8'))} for path in paths}


def fixed_weights(perception):
    """Same gates, usability, freshness, model scores and engine; no quality weighting."""
    base=perception.reliability
    if base is None: return perception
    entries=tuple(replace(r,score=1.) if r.domain == HealthDomain.PHYSICAL_SENSOR and r.eligibility == Eligibility.ELIGIBLE else r for r in base.observations)
    return replace(perception,reliability=replace(base,observations=entries))


class Comparison:
    def __init__(self):
        self.engines={k:FusionEngine() for k in ('fixed','adaptive','complete')}
        self.recovery=RecoveryMonitor(); self.missing=MissingSensorEngine(); self.calibration=PredictionCalibrator()
        self.counts={k:Counter() for k in self.engines}; self.timings=defaultdict(list)
        self.calibration_matches=0; self.issued=set(); self.status=defaultdict(Counter)

    def _time(self,name,fn):
        start=time.perf_counter_ns(); result=fn(); self.timings[name].append((time.perf_counter_ns()-start)/1e6); return result

    def observe(self,p):
        # All arms see exactly this perception observation and timestamp.
        self.last_results={}
        rel,report=self._time('recovery',lambda:self.recovery.assess(p))
        recovered=replace(p,reliability=rel,recovery=report)
        for name,current in (('fixed',fixed_weights(p)),('adaptive',p),('complete',recovered)):
            fused=self._time(name+'_fusion',lambda:self.engines[name].assess(current))
            self.last_results[name]=fused
            c=self.counts[name]; c['observations']+=1
            for a in fused.assessments:
                c['assessments']+=1; c['coverage_sum']+=a.coverage
                c['support_available']+=a.support is not None
                c['abstentions']+=a.support is None
                for contribution in a.contributions:
                    if contribution.eligible:
                        c['eligible_contributions']+=1
                        c['inferred_as_direct']+=contribution.evidence.origin != 'observed'
                        r=FusionEngine._reliability(current,contribution.evidence.modality,contribution.evidence.sensor_id,
                            contribution.evidence.semantic if contribution.evidence.modality=='gas' else None)
                        c['invalid_evidence_accepted']+=r is None or r.eligibility != Eligibility.ELIGIBLE
            if name=='complete':
                wrapped=FusedObservation(current,fused)
                missing=self._time('missing',lambda:self.missing.assess(wrapped))
                calibrated=self._time('recalibration',lambda:self.calibration.assess(MissingSensorObservation(wrapped,missing)))
                for entry in missing.reconstructions:
                    if entry.kind.value=='inferred': self.issued.add((entry.metric,entry.sensor_id,entry.timestamp_seconds))
                    c['numerical_'+entry.kind.value]+=1
                for entry in missing.inferences: c['cross_modal_'+entry.kind.value]+=1
                self.calibration_matches+=len(calibrated.calibration.comparisons)
        for key,component in p.components.items(): self.status[key][component.status]+=1
        return report

    def result(self):
        out={}
        for k,c in self.counts.items():
            d=dict(c); d['mean_effective_coverage']=c['coverage_sum']/c['assessments'] if c['assessments'] else None
            d['support_availability']=c['support_available']/c['assessments'] if c['assessments'] else None
            out[k]=d
        return {'configurations':out,'processing':{k:timing(v) for k,v in self.timings.items()},
                'statuses':{k:dict(v) for k,v in self.status.items()},
                'recalibration':{'issued_unique':len(self.issued),'matches':self.calibration_matches,
                    'match_rate':self.calibration_matches/len(self.issued) if self.issued else None}}


def mission(end_seconds=None):
    intervals=[FailureInterval(m,FailureMode(mode),start,end) for _,m,mode,start,end in SCENARIOS]
    injector=FailureInjector(intervals); compare=Comparison(); read_times=[]; complete_times=[]; model_times=defaultdict(list)
    warnings={}; restored={}; by_scenario=defaultdict(lambda:defaultdict(Counter)); now_last=None; start=time.perf_counter()
    load_start=time.perf_counter()
    pipeline=PerceptionPipeline(build_pipeline(ROOT/'config/missions/fire_scene_01.json'),failure_injector=injector)
    load_seconds=time.perf_counter()-load_start; load_errors=dict(pipeline._load_errors); reader_errors=dict(pipeline._reader_errors)
    health_times=[]; reliability_times=[]
    health_assess=pipeline.health_monitor.assess_mission; reliability_assess=pipeline.reliability_scorer.assess
    def timed_health(*args,**kwargs):
        t=time.perf_counter_ns(); value=health_assess(*args,**kwargs); health_times.append((time.perf_counter_ns()-t)/1e6); return value
    def timed_reliability(*args,**kwargs):
        t=time.perf_counter_ns(); value=reliability_assess(*args,**kwargs); reliability_times.append((time.perf_counter_ns()-t)/1e6); return value
    pipeline.health_monitor.assess_mission=timed_health; pipeline.reliability_scorer.assess=timed_reliability
    if torch.cuda.is_available(): torch.cuda.reset_peak_memory_stats()
    try:
        while True:
            t=time.perf_counter_ns(); p=pipeline.read(); elapsed=(time.perf_counter_ns()-t)/1e6
            if p is None: break
            if end_seconds is not None and p.timestamp_seconds >= end_seconds: break
            read_times.append(elapsed); now=p.timestamp_seconds; now_last=now
            report=compare.observe(p)
            complete_times.append(elapsed+sum(compare.timings[k][-1] for k in ('recovery','complete_fusion','missing','recalibration')))
            labels={label for label,_,_,a,b in SCENARIOS if a<=now<b} or {'clean_or_restoration'}
            for label in labels:
                for name,fused in compare.last_results.items():
                    c=by_scenario[label][name]; c['observations']+=1
                    for assessment in fused.assessments:
                        c['assessments']+=1; c['coverage_sum']+=assessment.coverage
                        c['support_available']+=assessment.support is not None
                        c['abstentions']+=assessment.support is None
            for name,c in p.components.items():
                latency=getattr(c.evidence,'latency_ms',None)
                if latency is not None and c.status in ('success','partial','uncertain','no_speech'): model_times[name].append(latency)
            for label,modality,mode,a,b in SCENARIOS:
                key=label+':'+modality
                if a <= now < b and key not in warnings:
                    aspect={'unavailable':HealthAspect.AVAILABILITY,'invalid':HealthAspect.VALIDITY,
                            'blackout':HealthAspect.SIGNAL_QUALITY,'clipping':HealthAspect.SIGNAL_QUALITY}[mode]
                    bad=[x for x in p.health.observations if x.modality==modality and x.aspect==aspect and x.domain != HealthDomain.AI_DETECTOR and x.state in (HealthState.DEGRADED,HealthState.STALE,HealthState.UNAVAILABLE,HealthState.INVALID,HealthState.FAILED)]
                    if bad: warnings[key]={'delay_seconds':now-a,'states':sorted(set(x.state.value for x in bad))}
                if now>=b and key not in restored:
                    row=next((x for x in report.observations if x.modality==modality and x.metric==('co_ppm' if modality=='gas' else None)),None)
                    if row is not None and row.state.value in ('restored','normal'): restored[key]=now-b
            if len(read_times)%1000==0: print('observations',len(read_times),'mission_seconds',round(now,2),flush=True)
    finally: pipeline.close()
    result=compare.result(); wall=time.perf_counter()-start
    result.update({'mission_id':'fire_scene_01','observations':len(read_times),'last_timestamp_seconds':now_last,
        'wall_seconds_including_load':wall,'model_and_mission_initialization_seconds':load_seconds,
        'perception_read_latency':timing(read_times),'complete_processing_latency_composed':timing(complete_times),
        'model_inference_latency':{k:timing(v) for k,v in model_times.items()},
        'health_latency':timing(health_times),'reliability_latency':timing(reliability_times),
        'scenario_results':{label:{name:{**dict(c),'mean_coverage':c['coverage_sum']/c['assessments'],
            'support_availability':c['support_available']/c['assessments']} for name,c in modes.items()} for label,modes in by_scenario.items()},
        'memory':process_memory(),'gpu_available':torch.cuda.is_available(),
        'gpu_peak_allocated_bytes':torch.cuda.max_memory_allocated() if torch.cuda.is_available() else None,
        'gpu_free_total_bytes':list(torch.cuda.mem_get_info()) if torch.cuda.is_available() else None,
        'model_load_errors':load_errors,'reader_errors':reader_errors,
        'failure_warning_delays':warnings,'recovery_duration_seconds':restored,
        'missed_or_unobserved_warning':[label+':'+m for label,m,_,_,_ in SCENARIOS if label+':'+m not in warnings],
        'scenarios':[{'label':l,'modality':m,'mode':mode,'start':a,'end':b} for l,m,mode,a,b in SCENARIOS],
        'final_speech_status':getattr(pipeline.final_speech_result,'status',None)})
    return result


def load_environment():
    """Read simulated mission CSVs only in the evaluation driver."""
    paths=(ROOT/'data/gas/fire_scene_01.csv',ROOT/'data/temperature/fire_scene_01.csv')
    merged={}
    for path in paths:
        with path.open(newline='',encoding='utf-8') as stream:
            for row in csv.DictReader(stream):
                t=float(row['timestamp_seconds']); dest=merged.setdefault(t,{})
                for metric in MissingSensorEngine.METRICS:
                    if metric in row: dest[metric]=float(row[metric])
    return [(t,v) for t,v in sorted(merged.items()) if len(v)==4]


def holdout(rows):
    """Select each metric's windows using evaluator-only values; inference sees no labels."""
    metrics=tuple(MissingSensorEngine.METRICS); result={}
    for metric in metrics:
        # Eight observations for causal history, followed by four withheld points.
        candidates=[]
        for i in range(8,len(rows)-4):
            window=rows[i-1:i+4]
            if any(abs(window[j+1][0]-window[j][0]-1)>1e-6 for j in range(4)): continue
            d=[window[j+1][1][metric]-window[j][1][metric] for j in range(4)]
            candidates.append((i,sum(d),sum(abs(x) for x in d)))
        if not candidates: continue
        selections={'stable':min(candidates,key=lambda x:x[2]), 'rising':max(candidates,key=lambda x:x[1]),
                    'falling':min(candidates,key=lambda x:x[1]), 'rapid':max(candidates,key=lambda x:x[2])}
        result[metric]={}
        for label,(index,slope,variation) in selections.items():
            source=SyntheticSource(); engines={m:MissingSensorEngine(method=m) for m in ('persistence','trend')}
            series={m:[] for m in engines}
            for t,row in rows[index-8:index]:
                fused=source.read(t,row)
                for engine in engines.values(): engine.assess(fused)
            for horizon,(t,truth) in enumerate(rows[index:index+4],1):
                # Withheld row and window label are not passed to any engine.
                fused=source.read(t,None)
                for method,engine in engines.items():
                    output=engine.assess(fused)
                    pred=next(x for x in output.reconstructions if x.metric==metric)
                    record={'horizon_seconds':horizon,'available':pred.kind.value=='inferred'}
                    if record['available']:
                        err=pred.value-truth[metric]
                        record.update({'prediction':pred.value,'withheld':truth[metric],'error':err,
                                       'range':list(pred.uncertainty_range),
                                       'covered':pred.uncertainty_range[0]<=truth[metric]<=pred.uncertainty_range[1]})
                    series[method].append(record)
            def summary(records):
                errors=[x['error'] for x in records if x['available']]
                return {'available':len(errors),'total':len(records),
                        'mae':sum(abs(e) for e in errors)/len(errors) if errors else None,
                        'rmse':math.sqrt(sum(e*e for e in errors)/len(errors)) if errors else None,
                        'heuristic_range_coverage':sum(x['covered'] for x in records if x['available'])/len(errors) if errors else None,
                        'by_outage_duration':records}
            result[metric][label]={'outage_start_seconds':rows[index][0], 'four_second_change':slope,
                                   'four_second_total_variation':variation,
                                   'methods':{m:summary(records) for m,records in series.items()}}
    return result


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--output',default='outputs/comparative_step28.json')
    parser.add_argument('--holdout-only',action='store_true'); parser.add_argument('--end-seconds',type=float); args=parser.parse_args()
    if args.end_seconds is not None and (not math.isfinite(args.end_seconds) or args.end_seconds <= 0): parser.error('--end-seconds must be finite and positive')
    result={'schema_version':1,'configuration':configuration(),'holdout':holdout(load_environment())}
    if not args.holdout_only: result['mission']=mission(args.end_seconds)
    path=ROOT/args.output; path.parent.mkdir(parents=True,exist_ok=True); path.write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf-8')
    print('wrote',path,flush=True)


if __name__=='__main__': main()
