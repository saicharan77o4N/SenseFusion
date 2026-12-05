"""Exercise interactive controls through the loopback dashboard and compare Step 40."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import partial
import gzip
import hashlib
from io import BytesIO
import json
from math import isclose
from pathlib import Path
from statistics import median, quantiles
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
BASELINE = 'cbdca69'
SENSORS = ('rgb', 'thermal', 'audio', 'gas', 'temperature', 'gps', 'lidar', 'imu')


def command_client(base):
    def send(action, *, compact=True, **fields):
        headers = {'Origin': base, 'Content-Type': 'application/json', 'X-SenseFusion-Command': '1'}
        if compact:
            headers.update({'X-SenseFusion-Telemetry': 'compact', 'X-SenseFusion-Visualization': '1'})
        request = Request(base + '/api/command', data=json.dumps(dict(action=action, **fields)).encode(),
                          headers=headers)
        # Recorded FireWatch and AST initialization can be slow on a cold machine.
        with urlopen(request, timeout=180) as response:
            body = response.read()
        return json.loads(body), len(body)
    return send


@contextmanager
def dashboard():
    from dashboard.server import DashboardHTTPServer
    from dashboard.service import DashboardService, open_player
    server = DashboardHTTPServer(0, DashboardService(partial(open_player, optimized_playback=True)))
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield 'http://' + server.authority
    finally:
        server.shutdown()
        worker.join()
        try:
            server.mission_call(server.service.close)
        finally:
            server.server_close()


def series(values):
    return dict(samples=len(values), median=round(median(values), 3),
                p95=round(quantiles(values, n=100, method='inclusive')[94], 3) if len(values) > 1 else values[0],
                maximum=round(max(values), 3))


def digest_value(value):
    if isinstance(value, dict):
        return {k: digest_value(v) for k, v in value.items() if k != 'clock_id'}
    if isinstance(value, list):
        return [digest_value(v) for v in value]
    return value


def compare_evidence(previous, updated, statistics):
    if type(previous) is not type(updated):
        return False
    if isinstance(previous, dict):
        return previous.keys() == updated.keys() and all(
            compare_evidence(value, updated[key], statistics) for key, value in previous.items())
    if isinstance(previous, list):
        return len(previous) == len(updated) and all(compare_evidence(left, right, statistics)
                                                    for left, right in zip(previous, updated))
    if isinstance(previous, float) and previous != updated:
        statistics['float_differences'] += 1
        statistics['maximum_absolute_difference'] = max(statistics['maximum_absolute_difference'], abs(previous-updated))
        return isclose(previous, updated, rel_tol=1e-9, abs_tol=1e-9)
    return previous == updated


def capture_normal(trace, *, require_controls):
    digest = hashlib.sha256()
    wall = []
    lengths = []
    assessment_lengths = []
    with gzip.open(trace, 'wt', encoding='utf-8') as evidence, dashboard() as address:
        command = command_client(address)
        command('start', mission='demo', paused=True)
        command('set_speed', speed=None)
        command('resume')
        started = perf_counter()
        ticks = 0
        while True:
            start = perf_counter()
            packet, size = command('poll')
            status = packet['playback']
            assert ('sensor_controls' in status) == require_controls, 'Incorrect checkout loaded for comparison'
            runtime = status['runtime']
            if runtime['state'] == 'completed':
                break
            assert runtime['state'] == 'running', runtime['errors']
            ticks = runtime['processed_ticks']
            wall.append((perf_counter() - start) * 1000)
            lengths.append(size)
            material = [packet['visualization']]
            if status['assessment_due']:
                assessed, length = command('assess')
                assessment_lengths.append(length)
                material.append(assessed['assessment']['visual_spatial'])
            line = json.dumps(digest_value(material), sort_keys=True, separators=(',', ':')) + '\n'
            digest.update(line.encode())
            evidence.write(line)
        elapsed = perf_counter() - started
    assert ticks == 501
    return dict(ticks=ticks, evidence_digest=digest.hexdigest(), poll_ms=series(wall), poll_bytes=series(lengths),
                assessment_bytes=series(assessment_lengths), wall_seconds=round(elapsed, 3))


class Trial:
    def __init__(self, address):
        self.client = command_client(address)
        self.address = address
        self.packet = None
        self.command_ms = {}
        self.command_bytes = {}

    @property
    def playback(self):
        return self.packet['playback']

    @property
    def runtime(self):
        return self.playback['runtime']

    def command(self, action, *, compact=True, **fields):
        started = perf_counter()
        self.packet, size = self.client(action, compact=compact, **fields)
        self.command_ms.setdefault(action, []).append(1000 * (perf_counter() - started))
        self.command_bytes.setdefault(action, []).append(size)
        assert self.runtime['state'] != 'failed', self.runtime['errors']
        return self.packet

    def read(self, path, *, compact=False):
        headers = {'X-SenseFusion-Telemetry': 'compact', 'X-SenseFusion-Visualization': '1'} if compact else {}
        with urlopen(Request(self.address + path, headers=headers), timeout=30) as response:
            return json.load(response)

    def start(self, mission='demo'):
        self.command('start', mission=mission, paused=True)

    def step(self, count=1):
        checkpoints = {}
        for _ in range(count):
            result = self.command('step')
            now = self.runtime['last_timestamp_ns']
            visual = result['visualization']
            assert visual is not None
            for sensor in visual['sensors']:
                if sensor['recovery'] == 'restored':
                    checkpoints.setdefault(sensor['modality'], now)
        return checkpoints

    def override(self, operation, sensors=None):
        scope = {k: self.runtime['mission'][k] for k in ('mission_id', 'clock_id')}
        revision = self.playback['sensor_controls']['revision']
        identity = {k: self.runtime[k] for k in ('mission', 'last_timestamp_ns', 'processed_ticks', 'state')}
        self.command('sensor_override', operation=operation, sensors=sensors,
                     command_id=f'interactive-{revision + 1}', expected_revision=revision, **scope)
        assert all(self.runtime[k] == value for k, value in identity.items())
        return self.playback['sensor_action']

    def sample(self, name):
        runtime = self.read('/api/status')['playback']['runtime']
        tick = runtime['current']
        timestamp = runtime['last_timestamp_ns']
        visual = self.read('/api/status', compact=True)['visualization']
        assert visual['decision_timestamp_ns'] == timestamp
        sensors = [{k: row[k] for k in ('modality', 'availability', 'health', 'delivery', 'reliability',
                    'eligibility', 'recovery', 'recovery_factor')} for row in visual['sensors']]
        evidence = tick.get('rescue_events', [])
        if runtime['mode'] == 'recorded_perception':
            evidence = [event for row in tick['observations'] for event in row['rescue_events']]
        controls = self.playback['sensor_controls']
        disabled = set(controls['effective'])
        unexpected = []
        for event in evidence:
            if event['information_kind'] == 'observed' and any(e['modality'] in disabled for e in event['evidence']):
                unexpected.append(event['event_id'])
        for row in visual['fusion']:
            unexpected.extend(item['detector'] for item in row['contributions']
                              if item['eligible'] and item['modality'] in disabled)
        unexpected.extend(row['key'] for row in visual['measurements']
                          if row['kind'] == 'observed' and row['modality'] in disabled)
        nav = tick.get('navigation')
        if disabled.issuperset({'gps', 'lidar', 'imu'}) and nav and nav['state']['position_m'] is not None:
            unexpected.append('position_during_complete_navigation_outage')
        assert not unexpected, (name, unexpected)
        assessed = self.command('assess', force=True, compact=False)['assessment']
        assert assessed is not None and assessed['timestamp_ns'] == timestamp and assessed['mission'] == runtime['mission']
        report = assessed['data']
        route, impact = report.get('original_route'), report.get('original_impact')
        assert runtime['mode'] != 'synthetic' or report.get('preferred_candidate') is None
        counts = Counter(e['information_kind'] for e in evidence)
        reconstructions = [{k: row[k] for k in ('key', 'kind', 'method', 'value', 'interval', 'uncertainty', 'reasons')}
                           for row in visual['missing']]
        return dict(phase=name, timestamp_ns=timestamp, overrides=controls, sensors=sensors,
                    rescue_evidence_counts={kind: counts[kind] for kind in ('observed', 'inferred', 'unknown')},
                    reconstructions=reconstructions, recalibration='no prediction calibrator in this runtime',
                    navigation=None if nav is None else dict(mode=nav['mode'], **nav['state']),
                    return_requested=tick.get('return_requested'), return_trigger=tick.get('return_trigger'),
                    return_route=None if route is None else {k: route[k] for k in ('status', 'reasons')},
                    route_assessment=None if impact is None else dict(status=impact['status'],
                                                                     validation=impact['validation']['reasons']),
                    unexpected_evidence=unexpected)

    def result(self, phases, **extra):
        return dict(phases=phases, actions=self.read('/api/sensor-actions')['actions'],
                    latency_ms={k: series(v) for k, v in self.command_ms.items()},
                    response_bytes={k: series(v) for k, v in self.command_bytes.items()}, **extra)


def outage(address, sensors, *, bulk=False):
    trial = Trial(address)
    trial.start()
    trial.step(7)
    baseline = trial.sample('before_failure')
    trial.override('disable_all' if bulk else 'disable', None if bulk else sensors)
    paused = trial.sample('paused_with_pending_failure')
    assert paused['timestamp_ns'] == baseline['timestamp_ns']
    trial.step()
    failed = trial.sample('first_failed_decision')
    assert set(failed['overrides']['effective']) == set(sensors)
    assert all(row['delivery'] == 'unavailable' for row in failed['sensors'] if row['modality'] in sensors)
    trial.override('restore_all' if bulk else 'restore', None if bulk else sensors)
    trial.step()
    restarting = trial.sample('first_restoration_decision')
    assert any(row['recovery'] in ('recovering', 'unavailable') for row in restarting['sensors'] if row['modality'] in sensors)
    validated = trial.step(25)
    recovered = trial.sample('after_recovery_window')
    if bulk:
        assert failed['navigation']['position_m'] is None
        assert recovered['navigation']['position_m'] is not None
        assert recovered['navigation']['segment'] != baseline['navigation']['segment']
    result = trial.result([baseline, paused, failed, restarting, recovered], validated_recovery_ns=validated)
    trial.command('stop')
    return result


def navigation_outage(address):
    trial = Trial(address)
    trial.start()
    trial.step(7)
    initial = trial.sample('before_failure')
    trial.override('disable', ['gps'])
    trial.step()
    gps = trial.sample('gps_outage')
    assert gps['return_requested']
    trial.override('disable', ['lidar', 'imu'])
    trial.step()
    all_nav = trial.sample('complete_navigation_outage')
    assert all_nav['navigation']['position_m'] is None
    trial.override('restore', ['gps', 'lidar', 'imu'])
    validated = trial.step(20)
    again = trial.sample('after_recovery_window')
    assert again['navigation']['segment'] != initial['navigation']['segment']
    result = trial.result([initial, gps, all_nav, again], validated_recovery_ns=validated)
    trial.command('stop')
    return result


def overlap(address):
    trial = Trial(address)
    trial.start()
    trial.step(31)
    scheduled = trial.sample('scheduled_rgb_blackout')
    trial.override('disable', ['rgb'])
    trial.step()
    combined = trial.sample('combined_failure')
    trial.override('restore', ['rgb'])
    trial.step()
    manual_cleared = trial.sample('restore_during_scheduled_failure')
    assert manual_cleared['overrides']['scheduled'] == {'rgb': 'blackout'}
    assert manual_cleared['overrides']['effective'] == []
    assert manual_cleared['sensors'][0]['delivery'] == 'blackout'
    validated = trial.step(24)
    after = trial.sample('after_schedule_and_recovery_window')
    result = trial.result([scheduled, combined, manual_cleared, after], validated_recovery_ns=validated)
    trial.command('stop')
    return result


def cycles_and_restart(address):
    trial = Trial(address)
    trial.start()
    trial.step(7)
    phases = []
    for index in range(3):
        trial.override('disable', ['audio'])
        repeated = trial.override('disable', ['audio'])
        assert repeated['status'] == 'no_change'
        trial.step()
        phases.append(trial.sample(f'cycle_{index + 1}_dropout'))
        trial.override('restore', ['audio'])
        validated = trial.step(6)
        phases.append(trial.sample(f'cycle_{index + 1}_restoration'))
    trial.override('disable_all')
    trial.step()
    phases.append(trial.sample('bulk_outage_before_restart'))
    clock = trial.runtime['mission']['clock_id']
    before = trial.result(phases, last_window_recovery_ns=validated)
    trial.command('restart', paused=True)
    after = trial.read('/api/sensor-actions')
    assert after['mission']['clock_id'] != clock and not after['actions']
    assert not trial.playback['sensor_controls']['effective'] and trial.playback['sensor_controls']['revision'] == 0
    trial.step()
    before['restart_sample'] = trial.sample('first_decision_on_new_clock')
    try:
        trial.command('sensor_override', mission_id=trial.runtime['mission']['mission_id'], clock_id=clock,
                      command_id='old-clock', operation='disable_all', expected_revision=0)
    except HTTPError as error:
        assert error.code == 409
        before['stale_clock_status'] = error.code
    else:
        raise AssertionError('Old-clock command was accepted')
    trial.command('stop')
    return before


def optimized_fire(address):
    trial = Trial(address)
    trial.start('fire')
    trial.step()
    first = trial.sample('paused_recorded_fire')
    supported = trial.playback['sensor_controls']['supported']
    assert set(supported) == {'rgb', 'thermal', 'audio', 'gas', 'temperature'}
    trial.command('set_speed', speed=None)
    trial.command('resume')
    counts = []
    for _ in range(8):
        count = trial.runtime['processed_ticks']
        trial.command('poll')
        counts.append(trial.runtime['processed_ticks'] - count)
        if trial.playback['assessment_due']:
            trial.command('assess')
    trial.override('disable_all')
    prior = trial.runtime['processed_ticks']
    trial.command('poll')
    assert trial.runtime['processed_ticks'] - prior == 1
    failed = trial.sample('first_eligible_optimized_dropout')
    assert trial.playback['sensor_controls']['effective'] == sorted(supported)
    assert all(row['availability'] == 'unavailable' for row in failed['sensors'] if row['modality'] in supported)
    trial.command('pause')
    trial.override('restore_all')
    trial.step()
    restored = trial.sample('recorded_restoration')
    result = trial.result([first, failed, restored], normal_batch_sizes=counts, dropout_boundary_batch_size=1)
    trial.command('stop')
    return result


def concurrent_commands(address):
    trial = Trial(address)
    trial.start()
    trial.step()
    identity = trial.runtime['mission']
    shared = dict(operation='disable', expected_revision=0, mission_id=identity['mission_id'], clock_id=identity['clock_id'])

    def send(sensor):
        fields = dict(command_id=f'concurrent-{sensor}', sensors=[sensor], **shared)
        try:
            reply, _ = trial.client('sensor_override', **fields)
        except HTTPError as error:
            return error.code, fields, None
        return 200, fields, reply['playback']['sensor_action']

    with ThreadPoolExecutor(max_workers=2) as clients:
        results = sorted(clients.map(send, ('rgb', 'thermal')), key=lambda reply: reply[0])
    assert [reply[0] for reply in results] == [200, 409]
    _, fields, original = results[0]
    trial.command('step')
    replay = trial.command('sensor_override', **fields)['playback']['sensor_action']
    assert replay['command_id'] == original['command_id'] and replay['status'] == 'applied'
    assert len(trial.read('/api/sensor-actions')['actions']) == 1
    result = trial.result([trial.sample('winning_command_applied_once')], response_statuses=[200, 409])
    trial.command('stop')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT/'docs/INTERACTIVE_FAILURE_41_RESULTS.json')
    parser.add_argument('--capture-normal', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--trace', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    sys.path.insert(0, str(args.capture_normal or ROOT))
    if args.capture_normal:
        print(json.dumps(capture_normal(args.trace, require_controls=False)))
        return
    output_dir = ROOT/'outputs'
    output_dir.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix='step40-', dir=output_dir) as directory:
        archive = subprocess.check_output(['git', 'archive', '--format=zip', BASELINE], cwd=ROOT)
        with ZipFile(BytesIO(archive)) as source:
            source.extractall(directory)
        old_trace = Path(directory)/'baseline.jsonl.gz'
        new_trace = Path(directory)/'current.jsonl.gz'
        old = subprocess.check_output([sys.executable, '-B', __file__, '--capture-normal', directory,
                                       '--trace', str(old_trace)], text=True)
        baseline = json.loads(old)
        current = capture_normal(new_trace, require_controls=True)
        comparison = dict(relative_tolerance=1e-9, absolute_tolerance=1e-9,
                          float_differences=0, maximum_absolute_difference=0.)
        with gzip.open(old_trace, 'rt', encoding='utf-8') as previous, gzip.open(new_trace, 'rt', encoding='utf-8') as updated:
            for index, (old_tick, new_tick) in enumerate(zip(previous, updated, strict=True)):
                if old_tick == new_tick:
                    continue
                old_value, new_value = json.loads(old_tick), json.loads(new_tick)
                if not compare_evidence(old_value, new_value, comparison):
                    (output_dir/'step41_normal_mismatch.json').write_text(
                        json.dumps(dict(index=index, baseline=old_value, current=new_value), indent=2), encoding='utf-8')
                    raise AssertionError('Normal demo evidence changed. See outputs/step41_normal_mismatch.json')
    with dashboard() as address:
        scenarios = dict(individual={sensor: outage(address, [sensor]) for sensor in SENSORS},
                         rgb_thermal=outage(address, ['rgb', 'thermal']),
                         gas_temperature=outage(address, ['gas', 'temperature']),
                         gps_then_lidar_imu=navigation_outage(address),
                         complete_outage=outage(address, list(SENSORS), bulk=True),
                         scheduled_overlap=overlap(address), cycles_and_restart=cycles_and_restart(address),
                         optimized_fire=optimized_fire(address), concurrent_commands=concurrent_commands(address))
    result = dict(schema_version=1, baseline_commit=BASELINE, same_normal_evidence=True,
                  normal_playback=dict(step_40=baseline, step_41=current, numeric_comparison=comparison,
                    median_poll_delta_bytes=current['poll_bytes']['median'] - baseline['poll_bytes']['median']),
                  scenarios=scenarios)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps(result['normal_playback'], indent=2))
    print(f'Wrote {args.output}')


if __name__ == '__main__':
    main()
