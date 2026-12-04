"""Step 34D: shared-input rescue evaluation; no changes to production modules."""
import argparse
from collections import Counter
from dataclasses import replace
import json
import math
from pathlib import Path
import sys
import time
from types import SimpleNamespace as N

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
from src.rescue import (MissionIdentity, EventKind, EventEvidence, InformationKind,
    RescueEvent, SpatialReference, SpatialObservation, SpatialMethod, RescueTracker,
    prioritize_incidents, HazardExtent, ExtentMethod, RescueRouteEvaluator)
from src.rescue.prioritization import snapshot_tracks
from src.navigation.adaptive_navigation import NavigationState, NavigationDecision, NavigationMode
from src.navigation.trajectory_cache import TrajectoryCache
from src.navigation.return_planner import ReturnPlanner
from src.navigation.route_validator import LidarEvidence, LocalizedSensorPose, SpatialCoverage
from src.sensor_health import Eligibility, HealthState

NS = 1_000_000_000


def latency(values):
    return dict(n=len(values), median_ms=float(np.median(values)),
                p95_ms=float(np.percentile(values, 95))) if values else None


def timed(fn, samples):
    start = time.perf_counter_ns()
    result = fn()
    samples.append((time.perf_counter_ns()-start)/1e6)
    return result


class EvaluationTracker(RescueTracker):
    """Evaluator-only accounting of evicted observations; no policy changes."""
    def __init__(self, mission):
        super().__init__(mission)
        self.evicted_observations = 0

    def _evict(self):
        before = {k: t.observation_count for k, t in self._tracks.items()}
        super()._evict()
        self.evicted_observations += sum(v for k, v in before.items() if k not in self._tracks)

    def totals(self):
        return dict(tracks_created=self._next_id-1,
                    tracks_evicted=self._evicted_tracks,
                    accepted_observations=self.evicted_observations + sum(
                        t.observation_count for t in self._tracks.values()))


def recorded(end_seconds=None):
    import torch
    from src.acquisition.failure_injection import FailureInjector, FailureInterval, FailureMode
    from src.acquisition.mission_loader import build_pipeline
    from src.perception.perception_pipeline import PerceptionPipeline
    from src.fusion import FusionEngine, FusedObservation, MissingSensorEngine
    from src.sensor_health import RecoveryMonitor
    from src.rescue import events_from_fusion
    from scripts.evaluate_comparative import SCENARIOS
    from scripts.evaluate_acoustic_perception import process_memory
    mission = MissionIdentity('fire_scene_01', 'step34d_relative_seconds', False)
    tracker = EvaluationTracker(mission)
    fusion, missing, recovery = FusionEngine(), MissingSensorEngine(), RecoveryMonitor()
    injector = FailureInjector([FailureInterval(m, FailureMode(mode), a, b)
                                for _, m, mode, a, b in SCENARIOS])
    pipeline = PerceptionPipeline(build_pipeline(ROOT/'config/missions/fire_scene_01.json'),
                                  failure_injector=injector)
    counts, types, severities, phase_counts = Counter(), Counter(), Counter(), {}
    unique_ids = set()
    adapter_ms, tracker_ms, snapshot_ms, priority_ms = [], [], [], []
    timeline, previous_states = [], {}
    transitions = Counter()
    last = None
    next_report = 0
    peak_tracks = 0
    final_priority = None
    started = time.perf_counter()
    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()

    def report(now, events):
        nonlocal peak_tracks, final_priority
        snap = timed(tracker.snapshot, snapshot_ms)
        priority = timed(lambda: prioritize_incidents(snap, now, unknown_events=tuple(
            e for e in events if e.information_kind is InformationKind.UNKNOWN)), priority_ms)
        tracks = list(snapshot_tracks(snap))
        peak_tracks = max(peak_tracks, len(tracks))
        states = Counter(t['state'] for t in tracks)
        current = {t['track_id']: t['state'] for t in tracks}
        for tid, state in current.items():
            old = previous_states.get(tid, 'new')
            if old != state:
                transitions[f'{old}->{state}'] += 1
        for tid in previous_states.keys()-current.keys():
            transitions['evicted_or_no_longer_retained'] += 1
        previous_states.clear(); previous_states.update(current)
        stale_attention = sum(r['stale_high_severity_attention'] for r in priority['incidents'])
        timeline.append(dict(timestamp_ns=now, states=dict(states), tracks=len(tracks),
                             stale_high_severity_attention=stale_attention,
                             unlocalized_tracks=len(snap['incidents']),
                             spatial_layers=len(snap['spatial_layers']), **tracker.totals()))
        final_priority = priority

    try:
        while (p := pipeline.read()) is not None:
            if end_seconds is not None and p.timestamp_seconds >= end_seconds:
                break
            if not math.isfinite(p.timestamp_seconds):
                raise ValueError(f"Nonfinite replay timestamp: {p.timestamp_seconds!r}")
            now = round(p.timestamp_seconds*NS)
            rel, recovery_report = recovery.assess(p)
            p = replace(p, reliability=rel, recovery=recovery_report)
            wrapped = FusedObservation(p, fusion.assess(p))
            missing_report = missing.assess(wrapped)
            # Synchronization can emit negative pre-roll ticks before mission zero.
            # Preserve upstream causal processing, but do not feed them to the
            # rescue contract, which requires nonnegative mission nanoseconds.
            if p.timestamp_seconds < 0:
                counts['pre_roll_ticks_excluded'] += 1
                print(f'Excluded pre-roll rescue tick: {p.timestamp_seconds:.9f} s', flush=True)
                continue
            events = timed(lambda: events_from_fusion(wrapped, mission, missing=missing_report), adapter_ms)
            counts['ticks'] += 1
            phase = next((label for label, _, _, a, b in SCENARIOS if a <= p.timestamp_seconds < b), 'clean_or_restoration')
            pc = phase_counts.setdefault(phase, Counter()); pc['ticks'] += 1
            for e in events:
                kind = e.information_kind.value
                counts[kind] += 1; pc[kind] += 1
                types[e.kind.value] += 1; severities[e.severity] += 1
                counts['localized_events'] += int(e.location is not None)
                if e.information_kind is not InformationKind.UNKNOWN:
                    counts['raw_alerts'] += 1
                    counts['repeated_event_id'] += int(e.event_id in unique_ids)
                    unique_ids.add(e.event_id)
                    if e.evidence and all(x.cached for x in e.evidence):
                        counts['cached_only_alerts'] += 1
            timed(lambda: tracker.update(now, events), tracker_ms)
            if now >= next_report:
                report(now, events)
                next_report = (now//NS+1)*NS
            last = (now, events)
            if counts['ticks'] % 1000 == 0:
                print('recorded ticks', counts['ticks'], 'seconds', p.timestamp_seconds, flush=True)
        if last is not None and (not timeline or timeline[-1]['timestamp_ns'] != last[0]):
            report(*last)
    finally:
        pipeline.close()
    totals = tracker.totals()
    return dict(mission='fire_scene_01', counts=dict(counts), event_types=dict(types),
                severity=dict(severities), unique_alert_event_ids=len(unique_ids),
                **totals, raw_minus_accepted=counts['raw_alerts']-totals['accepted_observations'],
                phase_counts={k:dict(v) for k,v in phase_counts.items()},
                sampled_lifecycle_transitions=dict(transitions), timeline=timeline,
                peak_sampled_tracks=peak_tracks, final_priority=final_priority,
                latency=dict(adapter=latency(adapter_ms), tracker=latency(tracker_ms),
                             snapshot=latency(snapshot_ms), priority=latency(priority_ms)),
                wall_seconds=time.perf_counter()-started, memory=process_memory(),
                gpu_peak_allocated_bytes=torch.cuda.max_memory_allocated() if torch.cuda.is_available() else None,
                model_load_errors=dict(pipeline._load_errors), reader_errors=dict(pipeline._reader_errors),
                notes=['Negative synchronization pre-roll ticks are processed upstream but excluded from both rescue comparison arms; counts report exclusions.',
                       'Raw alerts exclude unknown conditions; include inferred numerical estimates.',
                       'Raw minus accepted includes cached, expired, duplicate and other unadmitted observations; not a pure duplicate count.',
                       'Reports sampled at one-second intervals; transitions and peak track count are sampled.',
                       'Recorded mission contains simulated audio/environment streams; no verified target spatial truth.',
                       'Memory covers whole process, not isolated tracker.'])


def synthetic():
    mission = MissionIdentity('synthetic_rescue_34d','synthetic_ns',True)
    ref = SpatialReference(mission,'lidar_segment_0','lidar_origin',0)
    tracker = EvaluationTracker(mission)
    def event(name, kind, t, point=None, severity='high', info=InformationKind.OBSERVED, cached=False):
        e = EventEvidence(f'{name}:{t}',t,name,'synthetic','controlled_fixture',kind.value,
                          measurement_id=f'{name}:measurement:{t}', reliability=.95, polarity='positive', cached=cached)
        x = RescueEvent(f'event:{name}:{t}',mission,kind,kind.value,info,t,(e,),severity=severity)
        if point is not None:
            x = x.with_spatial_evidence(SpatialObservation(ref,f'fix:{name}:{t}',e.evidence_id,t,t,
                      tuple(point),.01,SpatialMethod.SYNTHETIC_TRUTH,'controlled synthetic target fix'),ref)
        return x
    first = (event('person',EventKind.PERSON,0,(1.,2.,0.)),
             event('fire',EventKind.FIRE,0,(1.,0.,0.)),
             event('gas',EventKind.HAZARDOUS_GAS,0,None,'critical'))
    tracker.update(0, first+first)
    tracker.update(NS, (event('person',EventKind.PERSON,NS,(1.4,2.,0.)),
                        event('fire',EventKind.FIRE,NS,(1.,0.,0.),'critical'),
                        event('gas',EventKind.HAZARDOUS_GAS,NS,None,'critical')))
    # Incompatible spatial reference must not be attached to the event.
    e = event('person2',EventKind.PERSON,NS)
    other = replace(ref,mission=MissionIdentity('other','other_clock',True))
    wrong = e.with_spatial_evidence(SpatialObservation(other,'wrongfix',e.evidence[0].evidence_id,NS,NS,
                    (0.,0.,0.),.01,SpatialMethod.SYNTHETIC_TRUTH,'incompatible fixture'),ref)
    inferred = event('inferred',EventKind.PERSON,NS,(0.,0.,0.),info=InformationKind.INFERRED)
    snap = tracker.snapshot()
    tracks = list(snapshot_tracks(snap))
    checks = dict(three_tracks=len(tracks)==3, six_accepted=tracker.totals()['accepted_observations']==6,
                  moving_person_associated=any(t['kind']=='person' and t['observation_count']==2 for t in tracks),
                  escalated_fire=any(t['kind']=='fire' and t['severity']=='critical' for t in tracks),
                  incompatible_fix_rejected=wrong.location is None, inferred_fix_rejected=inferred.location is None)
    active = prioritize_incidents(snap,NS)
    tracker.update(7*NS,())
    stale = prioritize_incidents(tracker.snapshot(),7*NS)
    checks['outage_ages_not_resolves']=all(t['state']=='stale' for t in snapshot_tracks(tracker.snapshot()))
    checks['stale_critical_attention']=any(r['kind']=='hazardous_gas' and r['stale_high_severity_attention'] for r in stale['incidents'])
    tracker.update(8*NS,(event('gas',EventKind.HAZARDOUS_GAS,8*NS,None,'critical'),))
    recovery = prioritize_incidents(tracker.snapshot(),8*NS)
    checks['recovery_visible']=any(r['kind']=='hazardous_gas' and r['state']=='active' for r in recovery['incidents'])

    # Isolated route cases share real planner/validator contracts and known geometry.
    cache = TrajectoryCache(overrides={'min_distance_m':.1})
    def decision(t,x):
        s = NavigationState(t,(x,0.,0.),ref.coordinate_frame,t,((1.,0.,0.),(0.,1.,0.),(0.,0.,1.)),
            ref.coordinate_frame,t,None,0,.01,.001,t!=0,'measurement_derived','measurement_derived','lidar_origin')
        return NavigationDecision(s,NavigationMode.LIDAR_ONLY,('lidar',),(('lidar',1.),),None,False,(),('synthetic',))
    cache.observe(decision(0,0.)); d=decision(NS,2.); cache.observe(d)
    route=ReturnPlanner(cache,mission_start_confirmed=True).plan(d)
    def lidar(obstacle):
        pts=np.array([[-1.,0.,0.] if obstacle else [0.,8.,0.]],dtype=float)
        scan=N(timestamp_ns=NS,coordinate_frame='os1_lidar',sensor_id='synthetic_lidar',xyz=pts,point_count=len(pts))
        h=N(modality='lidar',decision_timestamp_ns=NS,sensor_id=scan.sensor_id,measurement_timestamp_ns=NS,
            reliability=N(eligibility=Eligibility.ELIGIBLE,effective_score=1.),
            **{k:HealthState.HEALTHY for k in ('availability','freshness','validity','signal_quality','temporal_stability')})
        pose=np.eye(4);pose[0,3]=2.
        return LidarEvidence('scan',scan,N(timestamp_ns=NS,sensors=(h,)),
            LocalizedSensorPose(NS,ref.coordinate_frame,0,'lidar_origin',pose,.01,.001,True,'synthetic pose'))
    coverage=tuple(SpatialCoverage('coverage:'+k,k,NS,ref.coordinate_frame,'lidar_origin',0,(1.,0.,0.),10.,0.,
                 'scan' if k=='obstacle' else 'synthetic_survey','controlled synthetic coverage',True,True)
                 for k in ('obstacle','hazard'))
    cases={}
    for label, obstacle, hazard, extent_ok, with_coverage, expected in (
        ('clear',False,False,False,True,'provisionally_clear'),
        ('obstacle',True,False,False,True,'blocked'),
        ('hazard',False,True,True,True,'hazardous'),
        ('missing_extent',False,True,False,True,'unknown'),
        ('missing_coverage',False,False,False,False,'unknown'),
        ('obstacle_and_hazard',True,True,True,True,'blocked')):
        tr=RescueTracker(mission); extents=[]
        ev=event('route_fire',EventKind.FIRE,NS,(1.,0.,0.),'critical')
        tr.update(NS,(ev,) if hazard else ())
        if hazard and extent_ok:
            tid=next(snapshot_tracks(tr.snapshot()))['track_id']
            extents=[HazardExtent(tid,ref,'extent:'+label,ev.evidence[0].evidence_id,NS,(1.,0.,0.),.3,.01,
                                 ExtentMethod.SYNTHETIC_TRUTH,'controlled known hazard boundary','critical')]
        impact=RescueRouteEvaluator().evaluate(tr.snapshot(),route,d,ref,hazard_extents=extents,
                       lidar_observations=(lidar(obstacle),),coverage=coverage if with_coverage else ())['route_impact']
        cases[label]={'expected':expected,'actual':impact['status'],'impact':impact}
    checks.update({f'route_{k}':v['expected']==v['actual'] for k,v in cases.items()})
    return dict(checks=checks, all_passed=all(checks.values()), route_cases=cases,
                active=active, stale=stale, recovery=recovery, tracking=tracker.totals(),
                notes=['Controlled interface fixtures; synthetic truth supplies target fixes and hazard extents.',
                       'Route coverage is explicitly assumed in synthetic cases, not inferred by the system.'])


def plot(result, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    recorded_result=result.get('recorded')
    if recorded_result and recorded_result['timeline']:
        rows=recorded_result['timeline']; t=[x['timestamp_ns']/NS for x in rows]
        fig,ax=plt.subplots(figsize=(9,4))
        for name in ('active','stale','resolved'):
            ax.plot(t,[x['states'].get(name,0) for x in rows],label=name)
        ax.set(xlabel='Mission time (s)',ylabel='Retained incident tracks',title='Recorded rescue incidents (unlocalized)')
        ax.legend();fig.tight_layout();fig.savefig(output/'rescue_recorded.png',dpi=150);plt.close(fig)
    fig,ax=plt.subplots(figsize=(7,5))
    for row in result['synthetic']['active']['incidents']:
        e=row['latest_event']; loc=e['location']
        if loc:
            x,y,_=loc['position_m'];ax.scatter(x,y,label=e['kind']);ax.annotate(e['kind'],(x,y),xytext=(5,5),textcoords='offset points')
    ax.plot([0,2],[0,0],ls='--',label='candidate path (route fixture)');ax.set(xlabel='Local x (m)',ylabel='Local y (m)',title='Synthetic rescue geometry — independent of recorded fire')
    ax.set_aspect('equal',adjustable='datalim');ax.legend();fig.tight_layout();fig.savefig(output/'rescue_synthetic.png',dpi=150);plt.close(fig)


def main():
    p=argparse.ArgumentParser();p.add_argument('--synthetic-only',action='store_true');p.add_argument('--end-seconds',type=float);p.add_argument('--output',default='outputs/rescue_step34d.json');args=p.parse_args()
    if args.end_seconds is not None and (not math.isfinite(args.end_seconds) or args.end_seconds<=0):p.error('positive finite end time required')
    result={'schema_version':1,'synthetic':synthetic()}
    print('Synthetic checks:',json.dumps(result['synthetic']['checks'],indent=2),flush=True)
    if not result['synthetic']['all_passed']:
        raise SystemExit('Synthetic regression failed; inspect checks before recorded replay')
    if not args.synthetic_only:result['recorded']=recorded(args.end_seconds)
    path=ROOT/args.output;path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(result,allow_nan=False,separators=(',',':')),encoding='utf-8')
    plot(result,path.parent)
    if 'recorded' in result:
        r=result['recorded'];print(json.dumps({k:r[k] for k in ('counts','unique_alert_event_ids','tracks_created','tracks_evicted','accepted_observations','raw_minus_accepted','latency','memory','model_load_errors','reader_errors')},indent=2))
    print('Wrote',path,flush=True)


if __name__=='__main__':main()
