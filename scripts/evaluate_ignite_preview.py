"""Evaluate IGNITE and a fixed GPS/RGB readout on the same faulted deliveries."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import sys
import time
import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dashboard.service import open_player


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=Path('outputs/ignite43_integrated.json'))
    parser.add_argument('--interactive', action='store_true', help='Replay with no scheduled dropouts')
    parser.add_argument('--extended', action='store_true', help='Include the simulated return phase')
    args = parser.parse_args()
    cv2.setNumThreads(4)
    player = open_player('ignite', ignite_mode='interactive' if args.interactive else 'automated')
    modes = Counter()
    counts = Counter()
    detections = Counter()
    admitted = Counter()
    incidents = Counter()
    fire_candidates = []
    admitted_windows = []
    transitions = {}
    previous = {}
    latencies = []
    boundaries = {}
    start = time.perf_counter()
    try:
        player.start(paused=True)
        replay_start = time.perf_counter()
        exploration_wall = None
        for _ in range(4000 if args.extended else 751):
            started = time.perf_counter()
            result = player.step()
            latencies.append((time.perf_counter() - started) * 1000)
            runtime = result['runtime']
            if runtime['state'] == 'failed':
                raise RuntimeError(str(runtime['errors']))
            if runtime['state'] == 'completed':
                latencies.pop()
                break
            tick = runtime['current']
            now = runtime['last_timestamp_ns']
            if now == 75_000_000_000:
                exploration_wall = time.perf_counter() - replay_start
                emergency = tick['return_execution']
                report = (player.assess(force=True) or {}).get('data', {})
            final = tick
            modes[tick['navigation']['mode']] += 1
            observation = tick['observations'][0]
            current = {row['task'] for row in observation['fusion']['assessments'] if any(
                c['eligible'] and c['weight'] > 0 and c['evidence']['task'] == row['task']
                for c in row['contributions'])}
            counts['adaptive_visual_support_ticks'] += bool(current & {'smoke', 'fire', 'person', 'thermal_hazard'})
            counts['fixed_rgb_support_ticks'] += bool(current & {'smoke', 'fire', 'person'})
            counts['adaptive_position_ticks'] += tick['navigation']['state']['position_m'] is not None
            gps = next(row for row in tick['health']['sensors'] if row['modality'] == 'gps')
            counts['fixed_gps_eligible_ticks'] += gps['reliability']['eligibility'] == 'eligible'
            if 28e9 <= now < 30e9:
                counts['dual_camera_abstention'] += not current
            for name, row in observation['perception'].items():
                for det in row.get('raw_candidates', ()):
                    detections[det['label']] += 1
                    if det['label'] == 'fire':
                        fire_candidates.append(dict(timestamp=det['timestamp_seconds'], confidence=det['confidence'],
                                                    bounds=det['bbox_xyxy']))
                for det in row.get('detections', ()):
                    admitted[det['label']] += 1
                    t = det['timestamp_seconds']
                    if 5 <= t <= 20 or 68 <= t <= 74:
                        admitted_windows.append(dict(timestamp=t, label=det['label'],
                            confidence=det['confidence'], bounds=det['bbox_xyxy']))
            for event in tick['rescue_events']:
                incidents[event['information_kind']] += 1
            for name, row in observation['perception'].items():
                if name == 'thermal' and row['status'] == 'success':
                    counts['thermal_tiff_inferences'] += 1
            values = {f'delivery.{name}': row['status'] for name, row in tick['sensor_deliveries'].items()}
            values.update({f'recovery.{row["modality"]}': row['state'] for row in observation['recovery']['observations']})
            values.update({f'nav_recovery.{row["modality"]}': row['reliability']['recovery_state'] for row in tick['health']['sensors']})
            values.update(mode=tick['navigation']['mode'], segment=tick['navigation']['state']['segment'])
            for key, value in values.items():
                if key not in previous or previous[key] != value:
                    transitions.setdefault(key, []).append([now, value])
                previous[key] = value
            if now % 1_000_000_000 == 0 and now // 1_000_000_000 in (0, 15, 27, 28, 30, 36, 40, 48, 60, 65, 75):
                boundaries[str(now // 1_000_000_000)] = {
                    'mode': tick['navigation']['mode'],
                    'delivery': {k: v['status'] for k, v in tick['sensor_deliveries'].items()},
                    'position_uncertainty_m': tick['navigation']['state']['position_uncertainty_m'],
                }
            if now == 75_000_000_000:
                exploration_counts = dict(counts)
        wall = time.perf_counter() - replay_start
        impact = report.get('original_impact') or {}
        validation = impact.get('validation') or {}
        elapsed = final['relative_timestamp_ns'] / 1e9
        ordered = sorted(latencies)
        output = dict(ticks=sum(modes.values()), wall_seconds=wall, throughput=elapsed/wall,
            exploration_throughput=75/exploration_wall, exploration_wall_seconds=exploration_wall,
            elapsed_seconds=elapsed, emergency_execution=emergency, reference_state=final['reference_journey']['state'],
            inference_cache_hits=final['inference_cache_hits'],
            startup_seconds=replay_start-start, step_p50_ms=ordered[math.ceil(.50*len(ordered))-1],
            step_p95_ms=ordered[math.ceil(.95*len(ordered))-1],
            modes=modes, boundaries=boundaries, counts=counts, exploration_counts=exploration_counts, raw_detections=detections,
            admitted_detections=admitted, incident_reports=incidents, transitions=transitions,
            fire_candidates=fire_candidates, admitted_windows=admitted_windows,
            return_report=dict(preferred=report.get('preferred_candidate'), trigger=report.get('return_trigger'),
                               status=impact.get('status'), reasons=validation.get('reasons'),
                               route_status=validation.get('route_status')))
        try:
            import psutil
            memory = psutil.Process().memory_info()
            output['process_memory'] = dict(rss_bytes=memory.rss, peak_working_set_bytes=getattr(memory, 'peak_wset', None))
        except ImportError:
            pass
        import torch
        if torch.cuda.is_initialized():
            output['pytorch_cuda_memory'] = dict(device=torch.cuda.get_device_name(),
                peak_allocated_bytes=torch.cuda.max_memory_allocated(), peak_reserved_bytes=torch.cuda.max_memory_reserved())
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(output, indent=2) + '\n', encoding='utf-8')
        print(args.output)
    finally:
        player.stop()


if __name__ == '__main__':
    main()
