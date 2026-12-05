"""Reproduce Step 42 startup and recorded replay measurements through loopback."""
import argparse
from contextlib import contextmanager
from functools import partial
import gzip
from http.client import HTTPConnection
from io import BytesIO
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter, sleep
from uuid import uuid4
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
BASELINE = '0ced042'
PROFILES = ROOT / 'outputs' / 'firewatch-throughput'


@contextmanager
def server(overlay, *, delay=0):
    if overlay:
        from scripts.run_firewatch_candidate import activate
        activate(overlay)
    import cv2
    from dashboard.server import DashboardHTTPServer
    from dashboard.service import DashboardService, open_player
    cv2.setNumThreads(4)
    open_mission = partial(open_player, firewatch_backend='ort_cuda' if overlay else 'opencv_cpu', optimized_playback=True)

    def factory(key):
        if delay:
            from src.startup import report_startup
            report_startup('Controlled factory delay before opening the demo')
            sleep(delay)
        return open_mission(key)

    instance = DashboardHTTPServer(0, DashboardService(factory))
    worker = Thread(target=instance.serve_forever, kwargs={'poll_interval': .025}, daemon=True)
    worker.start()
    try:
        yield instance
    finally:
        instance.shutdown()
        worker.join()
        try:
            instance.mission_call(instance.service.close)
        finally:
            instance.server_close()


def request(server, path, command=None, headers=None, timeout=10):
    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=timeout)
    try:
        headers = dict(headers or {})
        if command is not None:
            headers.update({'Origin': 'http://' + server.authority, 'Content-Type': 'application/json',
                            'X-SenseFusion-Command': '1', 'X-SenseFusion-Telemetry': 'compact'})
        connection.request('POST' if command else 'GET', path, json.dumps(command) if command else None, headers)
        reply = connection.getresponse()
        body = json.loads(reply.read())
        return reply.status, body
    finally:
        connection.close()


def startup_trial(overlay, *, legacy=False):
    with server(overlay) as instance:
        output = []
        clock = None
        for name, command in (
            ('first_open_in_process', {'action': 'start', 'mission': 'fire', 'paused': True}),
            ('same_process_restart', {'action': 'restart', 'paused': True}),
        ):
            started = perf_counter()
            if legacy:
                code, snapshot = request(instance, '/api/command', command, timeout=180)
                assert code == 200
                packet_ms = 1000 * (perf_counter() - started)
                phases = []
                progress_rtt = []
            else:
                request_id = uuid4().hex
                headers = {'X-SenseFusion-Initialization': request_id}
                if clock:
                    headers['X-SenseFusion-Clock'] = clock
                code, payload = request(instance, '/api/command', command, headers)
                packet_ms = 1000 * (perf_counter() - started)
                assert code == 202
                ticket = payload['initialization']
                phases = [[ticket['stage'], ticket['elapsed_ms']]]
                progress_rtt = []
                previous = ticket['stage']
                while ticket['state'] == 'loading':
                    assert perf_counter() - started < 180
                    sleep(.09)
                    began = perf_counter()
                    code, payload = request(instance, '/api/initialization')
                    progress_rtt.append((perf_counter() - began) * 1000)
                    assert code == 200
                    ticket = payload['initialization']
                    assert ticket['id'] == request_id
                    if ticket['stage'] != previous:
                        previous = ticket['stage']
                        phases.append([previous, ticket['elapsed_ms']])
                assert ticket['state'] == 'ready', ticket
                code, snapshot = request(instance, '/api/status')
                assert code == 200
            runtime = snapshot['playback']['runtime']
            assert runtime['state'] == 'paused' and runtime['processed_ticks'] == 0
            assert runtime['mission']['clock_id'] != clock
            clock = runtime['mission']['clock_id']
            output.append(dict(trial=name, acknowledgement_ms=round(packet_ms, 3),
                               ready_ms=round((perf_counter() - started) * 1000, 3),
                               progress_median_rtt_ms=round(median(progress_rtt), 3) if progress_rtt else None,
                               phases=phases, processed_ticks=runtime['processed_ticks']))
    return output


def slow_startup_trial():
    """Cross the old deadline while reproducing duplicate and lost-reply handling."""
    with server(None, delay=31) as instance:
        headers = {'X-SenseFusion-Initialization': uuid4().hex}
        command = {'action': 'start', 'mission': 'demo', 'paused': True}
        start = perf_counter()
        code, _ = request(instance, '/api/command', command, headers)
        accepted_ms = round((perf_counter() - start) * 1000, 3)
        assert code == 202 and accepted_ms < 30000
        same, _ = request(instance, '/api/command', command, headers)
        other, _ = request(instance, '/api/command', command, {'X-SenseFusion-Initialization': uuid4().hex})
        mutation, _ = request(instance, '/api/command', {'action': 'poll'})
        assert (same, other, mutation) == (202, 409, 409)
        last_loading = 0
        while perf_counter() - start < 90:
            sleep(.2)
            code, payload = request(instance, '/api/initialization')
            ticket = payload['initialization']
            assert code == 200 and ticket['id'] == headers['X-SenseFusion-Initialization']
            if ticket['state'] == 'ready':
                break
            assert ticket['state'] == 'loading', ticket
            last_loading = ticket['elapsed_ms']
        assert ticket['state'] == 'ready' and last_loading > 30000
        code, snapshot = request(instance, '/api/status')
        runtime = snapshot['playback']['runtime']
        assert code == 200 and runtime['state'] == 'paused' and runtime['processed_ticks'] == 0
        return dict(acknowledgement_ms=accepted_ms, last_loading_ms=last_loading, ready_ms=ticket['elapsed_ms'],
                    duplicate_status=same, competing_status=other, poll_during_loading_status=mutation,
                    processed_ticks=runtime['processed_ticks'])


def export_baseline():
    directory = ROOT / 'outputs' / f'step42-baseline-{BASELINE}'
    if not (directory / 'dashboard' / 'server.py').is_file():
        archive = subprocess.check_output(['git', 'archive', '--format=zip', BASELINE], cwd=ROOT)
        with ZipFile(BytesIO(archive)) as files:
            files.extractall(directory)
    config = json.loads((ROOT/'config/missions/fire_scene_01.json').read_text(encoding='utf-8'))
    assets = [ROOT/name for name in config['paths'].values()]
    assets.extend(path for path in (ROOT/'models').rglob('*') if path.is_file())
    for source in assets:
        target = directory / source.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            # File hard links keep the configuration's real-path check inside the
            # exported project while sharing the unchanged local recording bytes.
            os.link(source, target)
    return directory


def run_profile(directory, label, paced, overlay):
    existing = directory / 'outputs' / 'firewatch-throughput' / f'{label}.json'
    saved = PROFILES / f'{label}.json'
    if saved.exists():
        return
    if not existing.exists():
        options = ['--paced'] if paced else []
        subprocess.run([sys.executable, '-B', 'scripts/profile_recorded_throughput.py', label,
                        '--overlay', str(overlay), '--compact', '--opencv-threads', '4', *options],
                       cwd=directory, check=True)
    if existing != saved:
        saved.write_bytes(existing.read_bytes())


def summarize_profile(data):
    hardware = data['hardware']
    return {**{k: data[k] for k in ('ticks', 'duration_s', 'wall_s', 'throughput_x', 'paced', 'opencv_threads',
                                    'native_bytes', 'placement', 'peak_ram')},
            'device_peak_vram_bytes': max(row['vram'] for row in hardware),
            'sampled_gpu_utilization_median': median(row['gpu'] for row in hardware),
            'sampled_process_cpu_median': median(row['cpu'] for row in hardware),
            'sampled_process_threads_median': median(row['threads'] for row in hardware),
            'stages': data['stages']}


def bundle_sizes():
    assets = ROOT / 'dashboard/frontend/dist/assets'
    result = {}
    for path in sorted(assets.glob('*.js')):
        data = path.read_bytes()
        result[path.stem.rsplit('-', 1)[0]] = {'bytes': len(data), 'gzip_bytes': len(gzip.compress(data, mtime=0))}
    assert 'Map3D' in result and 'SensorChart' in result, 'Build the React app before evaluation'
    return result


def simulation_parity(baseline):
    from scripts.evaluate_interactive_failures_41 import capture_normal, compare_evidence

    with TemporaryDirectory(prefix='step42-demo-', dir=ROOT / 'outputs') as directory:
        old_path = Path(directory) / 'old.jsonl.gz'
        new_path = Path(directory) / 'current.jsonl.gz'
        worker = [sys.executable, '-B', __file__, '--capture-simulation', str(old_path),
                  '--source-root', str(baseline)]
        old = json.loads(subprocess.check_output(worker, cwd=ROOT, text=True))
        current = capture_normal(new_path, require_controls=True)
        comparison = dict(relative_tolerance=1e-9, absolute_tolerance=1e-9,
                          float_differences=0, maximum_absolute_difference=0.)
        decisions = 0
        with gzip.open(old_path, 'rt', encoding='utf-8') as previous, gzip.open(new_path, 'rt', encoding='utf-8') as updated:
            for decisions, (before, after) in enumerate(zip(previous, updated, strict=True), start=1):
                assert before == after or compare_evidence(json.loads(before), json.loads(after), comparison), decisions
        assert decisions == 501, decisions
    return dict(matching_decisions=decisions, numeric_comparison=comparison, step41=old, step42=current)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--overlay', type=Path, default=ROOT/'outputs/firewatch-ort132/candidate')
    parser.add_argument('--recorded', action='store_true', help='Run any missing paired full profiles')
    parser.add_argument('--slow-startup', action='store_true', help='Exercise initialization past the old 30-second deadline')
    parser.add_argument('--simulation', action='store_true', help='Compare all 501 default demo decisions against Step 41')
    parser.add_argument('--capture-simulation', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--startup-only', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--source-root', type=Path, default=ROOT, help=argparse.SUPPRESS)
    parser.add_argument('--cpu-startup', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--output', type=Path, default=ROOT/'docs/DASHBOARD_42_RESULTS.json')
    args = parser.parse_args()
    sys.path.insert(0, str(args.source_root.resolve()))
    if args.capture_simulation:
        from scripts.evaluate_interactive_failures_41 import capture_normal
        print(json.dumps(capture_normal(args.capture_simulation, require_controls=True)))
        return
    overlay = None if args.cpu_startup else args.overlay.resolve()
    if args.startup_only:
        print(json.dumps(startup_trial(overlay, legacy=args.source_root.resolve() != ROOT)))
        return
    baseline = export_baseline()
    labels = ('step42-step41-unpaced', 'step42-step41-paced', 'step42-current-unpaced', 'step42-current-paced')
    if args.recorded:
        for directory, label, paced in zip((baseline, baseline, ROOT, ROOT), labels, (False, True, False, True)):
            run_profile(directory, label, paced, overlay)
    profiles = {label: json.loads((PROFILES / f'{label}.json').read_text(encoding='utf-8'))
                for label in labels if (PROFILES / f'{label}.json').exists()}
    comparisons = {}
    for label, data in profiles.items():
        assert data['ticks'] == 5564, f'{label} is a partial replay'
        old_label = labels[1 if data['paced'] and labels[1] in profiles else 0]
        old = profiles[old_label]
        comparisons[label] = dict(firewatch_frame_records_equal=data['fire_frames'] == old['fire_frames'],
                                  successful_component_counts_equal=all(data['stages'][name]['count'] == old['stages'][name]['count']
                                      for name in ('fire', 'person', 'thermal', 'yamnet', 'ast')))
        assert all(comparisons[label].values()), (label, comparisons[label])
    common = [sys.executable, '-B', __file__, '--startup-only', '--overlay', str(overlay)]
    old = json.loads(subprocess.check_output([*common, '--source-root', str(baseline)], cwd=ROOT, text=True).splitlines()[-1])
    new = json.loads(subprocess.check_output(common, cwd=ROOT, text=True).splitlines()[-1])
    cpu = json.loads(subprocess.check_output([*common, '--cpu-startup'], cwd=ROOT, text=True).splitlines()[-1])
    report = dict(schema_version=1, baseline_commit=BASELINE,
                  startup={'step41_cuda': old, 'step42_cuda': new, 'step42_cpu': cpu}, bundles=bundle_sizes(),
                  recorded={label: summarize_profile(data) for label, data in profiles.items()},
                  recorded_parity=comparisons,
                  targets={'unpaced_x': 1.2, 'paced_x': .99},
                  reference_step39={'full_unpaced_x': .840650, 'full_paced_x': .754970,
                                    'paced_evidence_lag_p95_ms': 57130})
    if args.slow_startup:
        report['startup']['controlled_delay'] = slow_startup_trial()
    if args.simulation:
        report['default_simulation'] = simulation_parity(baseline)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    print(args.output)


if __name__ == '__main__':
    main()
