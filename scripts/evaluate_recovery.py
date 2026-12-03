"""Deterministic recovery timelines and causal prediction comparisons."""
from dataclasses import replace
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.evaluate_missing_sensor import SyntheticSource
from scripts.evaluate_failure_injection import make_observation
from src.acquisition.failure_injection import FailureInjector, FailureInterval, FailureMode
from src.fusion import FusionEngine, FusedObservation, MissingSensorEngine, MissingSensorObservation, PredictionCalibrator
from src.perception.perception_pipeline import PerceptionObservation
from src.sensor_health import RecoveryMonitor, SensorHealthMonitor, ReliabilityScorer


def v(co): return {'co_ppm':co,'h2s_ppm':1.,'oxygen_percent':21.,'temperature_c':22.}
def get(report, modality, metric=None): return next(x for x in report.observations if x.modality==modality and x.metric==metric)


def numeric_demo():
    source=SyntheticSource(); recovery=RecoveryMonitor(); fusion=FusionEngine(); missing=MissingSensorEngine(); calibrator=PredictionCalibrator()
    recovery_times=[]; calibration_times=[]
    def step(now, data=None, stamp=None):
        base=source.read(now,data,source_timestamp=stamp).perception
        start=time.perf_counter_ns(); reliability,health=recovery.assess(base); recovery_times.append((time.perf_counter_ns()-start)/1e6)
        perception=replace(base,reliability=reliability,recovery=health)
        fused=FusedObservation(perception,fusion.assess(perception))
        report=missing.assess(fused)
        start=time.perf_counter_ns(); result=calibrator.assess(MissingSensorObservation(fused,report)); calibration_times.append((time.perf_counter_ns()-start)/1e6)
        return health,result
    timeline=[]
    for t in (1,2,3): step(t,v(1.))
    for t,value in ((4,3.),(5,5.),(6,7.)):
        health,prediction=step(t)
        timeline.append((t,'outage',get(health,'gas','co_ppm').state.value,get(health,'gas','co_ppm').recovery_factor))
        health,matched=step(t+.5,v(value),stamp=t)
        timeline.append((t+.5,'return',get(health,'gas','co_ppm').state.value,get(health,'gas','co_ppm').recovery_factor))
        for comparison in matched.calibration.comparisons:
            if comparison.prediction.metric == 'co_ppm':
                print('co_comparison',comparison.prediction.target_seconds,comparison.prediction.value,comparison.observed_value,comparison.signed_error)
        health,_=step(t+.6,v(value),stamp=t)
        entry=get(health,'gas','co_ppm'); timeline.append((t+.6,'repeat',entry.state.value,entry.recovery_factor))
    for t in (7,8,9):
        health,result=step(t,v(7.))
        entry=get(health,'gas','co_ppm'); timeline.append((t,'stable',entry.state.value,entry.recovery_factor))
    health,result=step(10)
    stats=next(x for x in result.calibration.metrics if x.metric=='co_ppm')
    print('numeric_timeline',timeline)
    print('co_calibration', 'n=',stats.comparison_count,'signed_mean=',stats.mean_signed_error,'mae=',stats.mae,'rmse=',stats.rmse,'adjustment=',stats.uncertainty_adjustment)
    # A fixed repeated, valid report isolates monitor/calibrator overhead.
    stable_base=source.read(11,v(7.)).perception
    recovery_benchmark=[]; calibration_benchmark=[]
    for _ in range(1000):
        start=time.perf_counter_ns(); recovery.assess(stable_base); recovery_benchmark.append((time.perf_counter_ns()-start)/1e6)
        start=time.perf_counter_ns(); calibrator.assess(result.original); calibration_benchmark.append((time.perf_counter_ns()-start)/1e6)
    for name,items in (('recovery',recovery_benchmark),('recalibration',calibration_benchmark)):
        items.sort(); print(name,'n=',len(items),'median_ms={:.4f} p95_ms={:.4f}'.format(statistics.median(items),items[int(.95*len(items))-1]))


def simultaneous_demo():
    injector=FailureInjector([FailureInterval(m,FailureMode.UNAVAILABLE,2,4) for m in ('rgb','thermal','audio','gas','temperature')])
    health=SensorHealthMonitor(); scorer=ReliabilityScorer.from_file(); monitor=RecoveryMonitor()
    for t in (1,2,3,4,5,6,7,8):
        mission,_=injector.apply_mission(make_observation(t),t)
        if t == 8:
            mission.environment.video.frames['rgb']=replace(mission.environment.video.frames['rgb'],sensor_id='replacement-rgb')
        report=health.assess_mission(mission,t)
        p=PerceptionObservation(t,mission,{},report,reliability=scorer.assess(report))
        _,recovery=monitor.assess(p)
        print('simultaneous',t,{m:(get(recovery,m,'co_ppm' if m=='gas' else None).state.value,
            get(recovery,m,'co_ppm' if m=='gas' else None).recovery_factor) for m in ('rgb','thermal','audio','gas','temperature')})


def single_demo():
    injector=FailureInjector([FailureInterval('rgb',FailureMode.UNAVAILABLE,2,4)])
    health=SensorHealthMonitor(); scorer=ReliabilityScorer.from_file(); monitor=RecoveryMonitor()
    for t in (1,2,3,4,5,6):
        mission,_=injector.apply_mission(make_observation(t),t)
        report=health.assess_mission(mission,t)
        p=PerceptionObservation(t,mission,{},report,reliability=scorer.assess(report))
        _,recovery=monitor.assess(p)
        print('single_rgb',t,get(recovery,'rgb').state.value,get(recovery,'rgb').recovery_factor)


if __name__=='__main__': numeric_demo(); single_demo(); simultaneous_demo()
