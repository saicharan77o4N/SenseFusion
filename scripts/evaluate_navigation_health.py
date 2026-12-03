"""Replay the independent 100-scan navigation subset under deterministic failures."""
from collections import Counter
import json
from pathlib import Path
import statistics
import sys
import time

ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from src.acquisition.mission_loader import build_pipeline
from src.navigation import NavigationHealthPipeline, NavigationFailureInjector, NavigationFailureInterval, NavigationFailureMode


def intervals(*spec): return tuple(NavigationFailureInterval(m,NavigationFailureMode(mode),int(a*1e9),int(b*1e9)) for m,mode,a,b in spec)
SCENARIOS={
    'clean':(), 'gps_disconnect':intervals(('gps','unavailable',2,4)),
    'gps_stale':intervals(('gps','stale',2,4)),
    'lidar_disconnect':intervals(('lidar','unavailable',2,4)),
    'lidar_density':intervals(('lidar','reduced_density',2,4)),
    'imu_disconnect':intervals(('imu','unavailable',2,4)),
    'imu_missing':intervals(('imu','missing_samples',2,4)),
    'simultaneous':intervals(('gps','unavailable',2,4),('lidar','reduced_density',2,4),('imu','unavailable',2,4))}


def evaluate(name,schedule):
    injector=NavigationFailureInjector(schedule); monitor_times=[]; counts={m:Counter() for m in ('gps','lidar','imu')}
    warnings={}; recovered={}; samples=[]; points=[]; ratios=[]; zeros=[]; imu_counts=[]; imu_gaps=[]; elapsed=0; clean_warnings=[]
    with NavigationHealthPipeline(build_pipeline(ROOT/'config/missions/newer_college_01.json'),injector=injector) as pipeline:
        assess=pipeline.monitor.assess
        def timed(obs):
            start=time.perf_counter_ns(); report=assess(obs); monitor_times.append((time.perf_counter_ns()-start)/1e6); return report
        pipeline.monitor.assess=timed
        while True:
            start=time.perf_counter_ns(); item=pipeline.read(); wall=(time.perf_counter_ns()-start)/1e6
            if item is None: break
            elapsed=item.observation.relative_timestamp_ns; samples.append(wall)
            for s in item.health.sensors:
                if name=='clean':
                    for aspect in ('availability','freshness','validity','signal_quality','temporal_stability'):
                        state=getattr(s,aspect)
                        if state.value in ('degraded','stale','unavailable','invalid','failed'):
                            clean_warnings.append({'timestamp_ns':elapsed,'modality':s.modality,'aspect':aspect,'state':state.value})
                counts[s.modality][s.reliability.recovery_state.value]+=1
                counts[s.modality]['eligibility_'+s.reliability.eligibility.value]+=1
                counts[s.modality]['quality_'+s.signal_quality.value]+=1
                if s.modality=='lidar' and 'valid_ratio' in s.metrics:
                    points.append(s.metrics['valid_nonzero_points']); ratios.append(s.metrics['valid_ratio']); zeros.append(s.metrics['reported_zero_range_returns'])
                if s.modality=='imu' and 'sample_count' in s.metrics:
                    imu_counts.append(s.metrics['sample_count']); imu_gaps.append(s.metrics['max_gap_ns'])
                if 2e9<=elapsed<4e9 and s.modality in {x.modality for x in schedule}:
                    if any(x.value in ('degraded','stale','unavailable','invalid','failed') for x in (s.availability,s.freshness,s.validity,s.signal_quality)):
                        warnings.setdefault(s.modality,{'delay_ns':elapsed-2_000_000_000,'states':[s.availability.value,s.freshness.value,s.validity.value,s.signal_quality.value], 'base':s.reliability.base_score,'effective':s.reliability.effective_score})
                if elapsed>=4e9 and s.modality in {x.modality for x in schedule} and s.modality not in recovered and s.reliability.recovery_state.value in ('normal','restored'):
                    recovered[s.modality]={'delay_ns':elapsed-4_000_000_000,'state':s.reliability.recovery_state.value,'factor':s.reliability.recovery_factor}
    def stats(values):
        values=[x for x in values if x is not None]
        return None if not values else {'min':min(values),'median':statistics.median(values),'max':max(values)}
    return {'scenario':name,'observations':len(samples),'duration_ns':elapsed,'counts':{m:dict(v) for m,v in counts.items()},
        'warnings':warnings,'clean_unexpected_warnings':clean_warnings,'missed_warnings':sorted({x.modality for x in schedule}-set(warnings)), 'restoration':recovered,
        'lidar_nonzero_points':stats(points),'lidar_valid_ratio':stats(ratios),'lidar_reported_zero_range_returns':stats(zeros),
        'imu_batch_samples':stats(imu_counts),'imu_max_gap_ns':stats(imu_gaps),
        'pipeline_latency_ms':{'median':statistics.median(samples),'p95':sorted(samples)[int(.95*(len(samples)-1))]},
        'health_latency_ms':{'median':statistics.median(monitor_times),'p95':sorted(monitor_times)[int(.95*(len(monitor_times)-1))]}}


def main():
    results={name:evaluate(name,schedule) for name,schedule in SCENARIOS.items()}
    path=ROOT/'docs/NAVIGATION_HEALTH_RESULTS.json'
    path.write_text(json.dumps(results,indent=2),encoding='utf-8'); print(json.dumps(results,indent=2))


if __name__=='__main__': main()
