"""Step 35F evaluation: recorded navigation and separate known-geometry fixtures.

No reference trajectory enters navigation. No recorded coverage is fabricated.
"""
import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace as N

os.environ.setdefault('OMP_NUM_THREADS', '1')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
from src.navigation.adaptive_navigation import NavigationDecision, NavigationMode, NavigationState
from src.navigation.route_validator import LidarEvidence, LocalizedSensorPose, SpatialCoverage
from src.rescue.mission_navigation import MissionNavigation
from src.rescue.models import (MissionIdentity, EventKind, EventEvidence, InformationKind,
    RescueEvent, SpatialReference, SpatialObservation, SpatialMethod)
from src.rescue.route_integration import ExtentMethod, HazardExtent
from src.sensor_health import Eligibility, HealthState

NS = 1_000_000_000
MISSIONS = ('newer_college_01', 'newer_college_extended_12_23')
SCENARIOS = {'clean': (), 'gps_failure': ('gps',), 'lidar_failure': ('lidar',),
             'simultaneous_failure': ('gps', 'lidar', 'imu')}


def latency(values):
    return None if not values else dict(n=len(values), median_ms=float(np.median(values)),
                                       p95_ms=float(np.percentile(values, 95)), max_ms=float(max(values)))


def timed(fn, values):
    start = time.perf_counter_ns()
    result = fn()
    values.append((time.perf_counter_ns() - start) / 1e6)
    return result


def current_lidar(scan, health, decision):
    """Use the exact published current pose, never a reference or retained pose.

    The estimator/validator independently checks the returned evidence.
    """
    s = decision.state
    if (scan is None or scan.timestamp_ns != s.timestamp_ns or 'lidar' not in decision.active_sources or
        s.position_timestamp_ns != s.timestamp_ns or s.orientation_timestamp_ns != s.timestamp_ns or
        s.position_origin != 'lidar_origin' or s.orientation_frame != s.position_frame or
        s.position_kind not in ('measurement_derived', 'corrected') or
        s.orientation_kind != 'measurement_derived' or s.position_m is None or s.orientation is None or
        s.position_uncertainty_m is None or s.orientation_uncertainty_rad is None or s.segment is None):
        return None
    transform = np.eye(4)
    transform[:3, :3] = s.orientation
    transform[:3, 3] = s.position_m
    pose = LocalizedSensorPose(s.timestamp_ns, s.position_frame, s.segment, 'lidar_origin', transform,
        s.position_uncertainty_m, s.orientation_uncertainty_rad, True, 'published adaptive navigation pose')
    return LidarEvidence(str(scan.scan_id), scan, health, pose)


def compact(r):
    original = r['original_route'] or {}
    impact = r['original_impact'] or {}
    alt = r['alternative'] or {}
    candidate = alt.get('candidate') or {}
    ray = r['ray_space'] or {}
    return dict(timestamp_ns=r['timestamp_ns'], gps_status=r['gps_status'], return_requested=r['return_requested'],
        trigger=r['return_trigger'], mode=r['navigation']['mode'], route_status=original.get('status'),
        route_reasons=original.get('reasons', ()), route_distance_m=original.get('distance_m'),
        original_status=impact.get('status'), segment_counts=impact.get('segment_counts', {}),
        alternative_status=alt.get('status'), alternative_distance_m=candidate.get('distance_m'),
        alternative_impact=(r['alternative_impact'] or {}).get('status'), preferred_candidate=r['preferred_candidate'],
        ray_available=ray.get('available', False), ray_reasons=ray.get('reasons', ()),
        sampled_rays=ray.get('sampled_rays', 0), hit_cells=len(ray.get('hit_cells', ())),
        ray_supported_cells=len(ray.get('ray_supported_cells', ())),
        confirmed_coverage=bool(ray.get('confirmed_obstacle_coverage') or ray.get('confirmed_hazard_coverage')),
        waypoint_count=len(r['trajectory']['waypoints']))


def recorded(mission_name, scenario):
    from src.acquisition.mission_loader import build_pipeline
    from src.navigation import (NavigationHealthPipeline, NavigationFailureInjector,
        NavigationFailureInterval, NavigationFailureMode)
    from src.navigation.adaptive_navigation import AdaptiveNavigationEngine
    mission = MissionIdentity(mission_name, f'step35f_epoch_ns_{scenario}', False)
    # Recorded start is not a confirmed safe exit or complete mission start.
    controller = MissionNavigation(mission, mission_start_confirmed=False)
    engine = AdaptiveNavigationEngine()
    intervals = [NavigationFailureInterval(m, NavigationFailureMode.UNAVAILABLE, 2*NS, 4*NS)
                 for m in SCENARIOS[scenario]]
    injector = NavigationFailureInjector(intervals) if intervals else None
    ticks = 0; manual_sent = False; previous_key = None; next_report = 0; last = None
    modes, gps_states, triggers = Counter(), Counter(), Counter()
    engine_ms, advance_ms, assess_ms, serialize_ms = [], [], [], []
    rows = []
    started = time.perf_counter()

    def report(item, decision):
        evidence = current_lidar(item.observation.lidar, item.health, decision)
        result = timed(lambda: controller.assess(mission, decision, primary_lidar=evidence,
                                                include_ray_space=True), assess_ms)
        # Check the exact dashboard payload can be serialized without NaN or live objects.
        encoded = timed(lambda: json.dumps(result, allow_nan=False, separators=(',', ':')), serialize_ms)
        row = compact(result)
        row.update(relative_ns=item.observation.relative_timestamp_ns, payload_bytes=len(encoded.encode('utf-8')))
        rows.append(row)

    with NavigationHealthPipeline(build_pipeline(ROOT/'config/missions'/f'{mission_name}.json'), injector=injector) as pipeline:
        while (item := pipeline.read()) is not None:
            decision = timed(lambda: engine.process(item), engine_ms)
            relative = item.observation.relative_timestamp_ns
            # GPS-failure replay exercises the automatic trigger only. Other scenarios
            # request a route manually to cover missions that have no GPS at startup.
            manual = scenario != 'gps_failure' and relative >= NS and not manual_sent
            manual_sent |= manual
            status = timed(lambda: controller.advance(mission, decision, health=item.health, manual_return=manual), advance_ms)
            ticks += 1; modes[decision.mode.value] += 1; gps_states[status['gps_status']] += 1
            if status['return_trigger'] is not None: triggers[status['return_trigger']] += 1
            key = (status['gps_status'], status['return_requested'], decision.mode.value,
                   decision.state.position_frame, decision.state.segment, decision.state.position_kind)
            # One-second cadence plus state transitions; never claim per-frame report timing.
            if relative >= next_report or key != previous_key:
                report(item, decision)
                next_report = (relative//NS + 1)*NS
            previous_key = key
            last = (item, decision)
        if last is not None and (not rows or rows[-1]['timestamp_ns'] != last[1].state.timestamp_ns):
            report(*last)
    if not ticks:
        raise RuntimeError(f'Empty recording: {mission_name}')
    return dict(ticks=ticks, reports=len(rows), modes=dict(modes), gps_states=dict(gps_states),
        return_trigger_ticks=dict(triggers), route_statuses=dict(Counter(r['route_status'] or 'not_requested' for r in rows)),
        original_statuses=dict(Counter(r['original_status'] or 'not_requested' for r in rows)),
        alternative_statuses=dict(Counter(r['alternative_status'] or 'not_attempted' for r in rows)),
        preferred_candidates=sum(r['preferred_candidate'] is not None for r in rows),
        provisionally_clear_reports=sum(r['original_status']=='provisionally_clear' or r['alternative_impact']=='provisionally_clear' for r in rows),
        confirmed_ray_coverage_reports=sum(r['confirmed_coverage'] for r in rows),
        available_ray_reports=sum(r['ray_available'] for r in rows),
        max_hit_cells=max(r['hit_cells'] for r in rows), max_supported_cells=max(r['ray_supported_cells'] for r in rows),
        max_payload_bytes=max(r['payload_bytes'] for r in rows), wall_seconds=time.perf_counter()-started,
        latency=dict(adaptive=latency(engine_ms), advance=latency(advance_ms), assess=latency(assess_ms),
                     json_serialization=latency(serialize_ms)), rows=rows)


M = MissionIdentity('step35f_controlled_scene', 'synthetic_ns', True)
REF = SpatialReference(M, 'local_0', 'lidar_origin', 0)


def nav(t, pos=(0.,0.,0.), continuity=True):
    valid = pos is not None
    s = NavigationState(t, pos, 'local_0' if valid else None, t if valid else None,
        ((1.,0.,0.),(0.,1.,0.),(0.,0.,1.)) if valid else None,
        'local_0' if valid else None, t if valid else None, None, 0 if valid else None,
        0. if valid else None, 0. if valid else None, continuity,
        'measurement_derived' if valid else 'unavailable', 'measurement_derived' if valid else 'unavailable',
        'lidar_origin' if valid else None)
    return NavigationDecision(s, NavigationMode.LIDAR_ONLY if valid else NavigationMode.UNAVAILABLE,
        ('lidar',) if valid else (), (), None, False, (), ('controlled_fixture',))


def gps(t, healthy):
    return N(timestamp_ns=t, sensors=(N(modality='gps', decision_timestamp_ns=t,
        availability=HealthState.HEALTHY if healthy else HealthState.UNAVAILABLE,
        freshness=HealthState.HEALTHY, validity=HealthState.HEALTHY,
        reliability=N(eligibility=Eligibility.ELIGIBLE if healthy else Eligibility.INELIGIBLE)),))


def fire(t, point=None, info=InformationKind.OBSERVED):
    e = EventEvidence(f'fire:{t}', t, 'fixture_camera', 'synthetic', 'fixture', 'fire',
                     measurement_id=f'fire_measurement:{t}', reliability=.95, polarity='positive')
    event = RescueEvent(f'event:{t}', M, EventKind.FIRE, 'fire', info, t, (e,), severity='critical')
    if point is not None:
        event = event.with_spatial_evidence(SpatialObservation(REF, f'fix:{t}', e.evidence_id, t,t,point,0.,
            SpatialMethod.SYNTHETIC_TRUTH,'controlled independent target fix'), REF)
    return event


def scene(obstacle):
    xyz = [(12*math.cos(i*math.pi/180),12*math.sin(i*math.pi/180),0.) for i in range(360)]
    if obstacle: xyz.append((3.,.45,0.))
    scan = N(timestamp_ns=NS, scan_id='synthetic_scan', coordinate_frame='os1_lidar', sensor_id='lidar',
             xyz=np.array(xyz), point_count=len(xyz))
    sensor = N(sensor_id='lidar', modality='lidar', decision_timestamp_ns=NS, measurement_timestamp_ns=NS,
        reliability=N(eligibility=Eligibility.ELIGIBLE, effective_score=1.),
        **{k:HealthState.HEALTHY for k in ('availability','freshness','validity','signal_quality','temporal_stability')})
    health = N(timestamp_ns=NS, sensors=(sensor,))
    cov = tuple(SpatialCoverage('fixture:'+k, k, NS, 'local_0','lidar_origin',0,(3.,0.,0.),10.,0.,
             'synthetic_scan' if k=='obstacle' else 'fixture_survey','independent synthetic coverage',True,True)
             for k in ('obstacle','hazard'))
    return scan, health, cov


def minimum_distance(path, point):
    x=np.asarray(point); distances=[]
    for a,b in zip(path,path[1:]):
        a,b=np.asarray(a),np.asarray(b); delta=b-a; norm=float(delta@delta)
        t=0. if norm==0 else float(np.clip((x-a)@delta/norm,0,1))
        distances.append(float(np.linalg.norm(x-(a+t*delta))))
    return min(distances) if distances else None


def synthetic():
    cases = {}; checks = {}; elapsed = []
    for label, obstacle, event_kind, independent, extent_ok, expected_original, expected_preferred in (
        ('clear',False,None,True,False,'provisionally_clear','original'),
        ('obstacle_detour',True,None,True,False,'blocked','alternative'),
        ('hazard_detour',False,'localized',True,True,'hazardous','alternative'),
        ('obstacle_without_coverage',True,None,False,False,'blocked',None),
        ('localized_without_extent',False,'localized',True,False,'unknown',None),
        ('unlocalized_hazard',True,'unlocalized',True,False,'blocked',None),
        ('inferred_hazard',False,'inferred',True,False,'unknown',None),
        ('clear_without_coverage',False,None,False,False,'unknown',None)):
        c=MissionNavigation(M, mission_start_confirmed=True)
        c.advance(M,nav(0,(6.,0.,0.),False),health=gps(0,True))
        d=nav(NS)
        ev=None if event_kind is None else fire(NS,(3.,0.,0.) if event_kind=='localized' else None,
            InformationKind.INFERRED if event_kind=='inferred' else InformationKind.OBSERVED)
        c.advance(M,d,health=gps(NS,False),events=() if ev is None else (ev,))
        ext=() if not extent_ok else (HazardExtent(1,REF,'extent',ev.evidence[0].evidence_id,NS,(3.,0.,0.),.8,0.,
                    ExtentMethod.SYNTHETIC_TRUTH,'controlled independent boundary','critical'),)
        scan,h,cov=scene(obstacle); e=current_lidar(scan,h,d)
        r=timed(lambda: c.assess(M,d,primary_lidar=e,coverage=cov if independent else (),hazard_extents=ext,
                                include_ray_space=True),elapsed)
        row=compact(r); checks[label]=row['original_status']==expected_original and row['preferred_candidate']==expected_preferred
        checks[label+'_no_ray_coverage']=not row['confirmed_coverage']
        candidate=(r['alternative'] or {}).get('candidate')
        path=[] if not candidate else [p['position_m'] for p in candidate['waypoints']]
        row['candidate_path_m']=path
        if expected_preferred=='alternative':
            checks[label+'_anchor_preserved']=bool(path) and path[0]==r['original_route']['waypoints'][0]['position_m'] and path[-1]==r['original_route']['waypoints'][-1]['position_m']
            min_dist=minimum_distance(path,(3.,.45,0.) if obstacle else (3.,0.,0.))
            row['independent_min_center_distance_m']=min_dist
            checks[label+'_geometry']=min_dist is not None and min_dist>(.5 if obstacle else 1.3)
        cases[label]=row
    # No stale assessment survives new decision, including total localization failure.
    c=MissionNavigation(M,mission_start_confirmed=True); c.advance(M,nav(0,(6.,0.,0.),False),health=gps(0,True))
    d=nav(NS); c.advance(M,d,health=gps(NS,False)); scan,h,cov=scene(False)
    first=c.assess(M,d,primary_lidar=current_lidar(scan,h,d),coverage=cov)
    new=nav(3*NS,None,False); status=c.advance(M,new,health=gps(3*NS,False))
    second=c.assess(M,new,coverage=cov)
    checks['total_loss_abstains']=first['preferred_candidate']=='original' and second['preferred_candidate'] is None and second['original_route']['status']=='rejected'
    checks['no_retained_clearance']='preferred_candidate' not in status
    cases['total_loss']=compact(second)
    c=MissionNavigation(M); s=c.advance(M,nav(0,continuity=False),health=gps(0,False))
    checks['startup_absence_no_automatic_return']=s['gps_status']=='unavailable_before_healthy' and not s['return_requested']
    return dict(checks=checks, all_passed=all(checks.values()), cases=cases, assess_latency=latency(elapsed))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--synthetic-only',action='store_true')
    parser.add_argument('--mission',choices=MISSIONS,help='Limit recorded evaluation to one mission')
    parser.add_argument('--scenario',choices=tuple(SCENARIOS),help='Limit recorded evaluation to one scenario')
    parser.add_argument('--output',default='outputs/mission_navigation_35f.json')
    args=parser.parse_args()
    result=dict(schema_version=1, synthetic=synthetic(), recorded={}, limitations=[
        'Recorded GPS is simulated where available; fire and navigation scenes and clocks remain separate.',
        'Recorded navigation has no independently confirmed mission start, obstacle volume or hazard coverage; no rescue events are supplied.',
        'Synthetic decision, coverage and target fixtures are not real-world validation.',
        'Recorded reports are sampled at one second plus state transitions, not every sensor tick.',
        'No reference poses enter inference; no flight command or operational clearance is generated.'])
    print('Synthetic checks:',json.dumps(result['synthetic']['checks'],indent=2),flush=True)
    failures=[]
    if not result['synthetic']['all_passed']: failures.append('synthetic checks failed')
    if not args.synthetic_only and not failures:
        for mission in ((args.mission,) if args.mission else MISSIONS):
            result['recorded'][mission]={}
            for scenario in ((args.scenario,) if args.scenario else SCENARIOS):
                r=recorded(mission,scenario); result['recorded'][mission][scenario]=r
                print(mission,scenario,json.dumps({k:v for k,v in r.items() if k!='rows'}),flush=True)
                if r['preferred_candidates'] or r['provisionally_clear_reports'] or r['confirmed_ray_coverage_reports']:
                    failures.append(f'{mission}/{scenario}: unsupported recorded clearance')
    result['failures']=failures
    path=ROOT/args.output; path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print('Wrote',path,flush=True)
    if failures: raise SystemExit('; '.join(failures))


if __name__=='__main__': main()
