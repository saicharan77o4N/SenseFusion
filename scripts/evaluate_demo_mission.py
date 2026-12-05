"""Step 37D: complete demo runtime. Truth is read only by this evaluator."""
from collections import Counter
import argparse
import json
import math
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
from src.runtime import create_simulated_runtime, PlaybackController, browser_payload
from src.simulation import FacilityEnvironment
from src.simulation.sensors import NS

ENV = ROOT / 'config/simulation/industrial_fire_demo_37d.json'
SENSORS = ROOT / 'config/simulation/sensors_demo_37d.json'


def evaluate(navigation_profile='baseline'):
    # Separate evaluator-only instance, not passed to the runtime or estimator.
    truth = FacilityEnvironment(ENV)
    initial = truth.snapshot().drone
    origin = np.asarray(initial.position_m)
    axes = np.asarray(initial.rotation_world_from_body)
    player = PlaybackController(create_simulated_runtime(ENV, sensor_config_path=SENSORS,
                                                        navigation_profile=navigation_profile), speed=None)
    counts, kinds, localized, impacts, phases, modes = (Counter() for _ in range(6))
    timings, assessment_ms, errors = [], [], []
    max_tick = max_report = 0
    clock_id = None
    initial_segment = None
    started = time.perf_counter()
    player.start()
    try:
        while True:
            before = time.perf_counter_ns()
            status = player.poll()
            timings.append((time.perf_counter_ns() - before) / 1e6)
            snap = status['runtime']; current = snap['current']
            if current is None:
                if snap['state'] != 'completed': raise RuntimeError(str(snap['errors']))
                break
            t = snap['last_timestamp_ns']
            if t != counts['ticks'] * NS // 10: raise ValueError('Missing or out-of-order decision')
            counts['ticks'] += 1
            counts['sensor_polls'] = current['processed_sensor_polls']
            if clock_id is None: clock_id = snap['mission']['clock_id']
            if snap['mission']['clock_id'] != clock_id or not snap['mission']['synthetic']:
                raise ValueError('Unexpected mission identity')
            max_tick = max(max_tick, len(json.dumps(browser_payload(status), allow_nan=False, separators=(',', ':')).encode()))
            nav = current['navigation']; state = nav['state']; modes[nav['mode']] += 1
            now_truth = truth.advance_to(t).drone
            if t == 0 and state['position_frame'] == 'lidar_segment_0' and state['position_m'] is not None and np.linalg.norm(state['position_m']) < 1e-8:
                initial_segment = state['segment']
            if (initial_segment is not None and state['segment'] == initial_segment and
                state['position_frame'] == 'lidar_segment_0' and state['position_kind'] == 'measurement_derived' and
                state['position_timestamp_ns'] == t and state['position_m'] is not None):
                expected = axes.T @ (np.asarray(now_truth.position_m) - origin)
                errors.append(float(np.linalg.norm(np.asarray(state['position_m']) - expected)))
            if state['orientation'] is None: counts['orientation_unavailable_ticks'] += 1
            if 42*NS <= t < 44*NS:
                phases['total_navigation_outage_ticks'] += 1
                phases['total_navigation_outage_abstained'] += int(state['position_m'] is None and state['orientation'] is None)
            if 34*NS <= t < 38*NS:
                phases['gps_outage_ticks'] += 1
                phases['gps_loss_latched'] += int(current['gps_status']=='lost_after_healthy' and current['return_requested'])
            if t == 34*NS: phases['gas_restored_delivery'] = int(current['sensor_deliveries']['gas']['restored'])
            if 3*NS <= t < 5*NS: phases['rgb_blackout_ticks'] += int(current['sensor_deliveries']['rgb']['status']=='blackout')
            for e in current['rescue_events']:
                kind, info = e['kind'], e['information_kind']
                kinds[f'{kind}/{info}'] += 1
                if e['location'] is not None:
                    localized[kind] += 1
                    counts['unsupported_localizations'] += int(info != 'observed')
                if kind=='hazardous_gas' and info=='observed' and e['severity'] in ('warning','critical'):
                    counts['gas_warning_occurrences'] += 1
                    if t >= 34*NS: phases['gas_warning_after_restoration'] += 1
                if kind=='temperature_alert' and info=='observed' and e['severity']=='critical':
                    counts['temperature_critical_occurrences'] += 1
                if 32*NS <= t < 34*NS and kind=='hazardous_gas' and info=='inferred' and e['estimate'] is not None:
                    phases['gas_outage_estimates'] += 1
                if 30*NS <= t < 31*NS and kind=='thermal_hazard' and info=='inferred':
                    phases['thermal_outage_inferences'] += 1
                if 3*NS <= t < 5*NS and info=='observed':
                    counts['rgb_blackout_observed_rgb'] += int(any(x['modality']=='rgb' for x in e['evidence']))
            if status['assessment_due']:
                before = time.perf_counter_ns(); report = player.assess()
                assessment_ms.append((time.perf_counter_ns()-before)/1e6)
                if report is None or report['timestamp_ns'] != t or report['mission'] != snap['mission']:
                    raise ValueError('Missing or stale assessment')
                data = report['data']; counts['assessments'] += 1
                counts['preferred'] += int(data['preferred_candidate'] is not None)
                for name in ('original_impact','alternative_impact'):
                    if data[name] is not None: impacts[data[name]['status']] += 1
                max_report = max(max_report, len(json.dumps(browser_payload(report),allow_nan=False,separators=(',', ':')).encode()))
            # Automatic GPS loss is exercised first. Cancel after outage recovery.
            if t == 46*NS: player.cancel_return()
        wall = time.perf_counter()-started
    finally:
        player.stop()
    checks = dict(all_ticks=counts['ticks']==501 and counts['sensor_polls']==5001,
                  eof_cleared=snap['state']=='completed' and snap['current'] is None,
                  person_localized=localized['person']>0, fire_localized=localized['fire']>0,
                  gas_warning=counts['gas_warning_occurrences']>0,
                  critical_temperature=counts['temperature_critical_occurrences']>0,
                  thermal_outage_inference=phases['thermal_outage_inferences']>0,
                  gas_outage_reconstruction=phases['gas_outage_estimates']>0,
                  gas_recovery=phases['gas_restored_delivery']==1 and phases['gas_warning_after_restoration']>0,
                  rgb_blackout=phases['rgb_blackout_ticks']==20 and counts['rgb_blackout_observed_rgb']==0,
                  gps_loss_return=phases['gps_outage_ticks']==phases['gps_loss_latched']==40,
                  total_navigation_abstention=phases['total_navigation_outage_ticks']==phases['total_navigation_outage_abstained']==20,
                  observed_only_localization=counts['unsupported_localizations']==0,
                  no_unsupported_clearance=counts['preferred']==impacts['provisionally_clear']==0)
    def stats(x): return dict(median_ms=float(np.median(x)),p95_ms=float(np.percentile(x,95))) if x else None
    return dict(checks=checks,counts=dict(counts),event_occurrences=dict(kinds),localized_occurrences=dict(localized),
                phases=dict(phases),modes=dict(modes),route_impacts=dict(impacts),wall_seconds=wall,
                unpaced_speed=50/wall,poll_latency=stats(timings),assessment_latency=stats(assessment_ms),
                max_browser_tick_bytes=max_tick,max_browser_assessment_bytes=max_report,
                first_segment_position_comparison=dict(n=len(errors),rmse_m=math.sqrt(sum(x*x for x in errors)/len(errors)) if errors else None,
                    max_error_m=max(errors) if errors else None),
                notes=['Synthetic evidence with actual shared algorithms on the user machine; no field accuracy claim.',
                       'Counts are event occurrences, not distinct targets.',
                       'First segment only: evaluator compares current measured-derived position to truth displacement in initial LiDAR axes, no fitted transform; no truth reaches decisions.',
                       'No independent volumetric/hazard coverage or extent provided. Detours with independent coverage are separate Step 35F controlled fixtures.'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--navigation-profile', choices=('baseline', 'dense_plane'), default='baseline')
    args = parser.parse_args()
    result = evaluate(args.navigation_profile)
    print(json.dumps(result, indent=2, allow_nan=False))
    name = 'demo_mission_37d' if args.navigation_profile == 'baseline' else 'demo_mission_40_dense_plane'
    path = ROOT / 'outputs' / f'{name}.json'
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print('Wrote',path)
    if not all(result['checks'].values()): raise SystemExit('Demo checks failed; inspect result')
