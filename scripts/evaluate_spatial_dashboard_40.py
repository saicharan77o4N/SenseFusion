"""Short loopback HTTP spatial contract and performance smoke."""
import argparse
from functools import partial
import json
from pathlib import Path
import sys
from threading import Thread
from time import perf_counter
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import psutil

from dashboard.server import DashboardHTTPServer, Handler
from dashboard.service import DashboardService, open_player


def command_client(base):
    def command(action, *, compact=True, **kwargs):
        presentation = {'X-SenseFusion-Telemetry': 'compact', 'X-SenseFusion-Visualization': '1'} if compact else {}
        request = Request(base + '/api/command', data=json.dumps(dict(action=action, **kwargs)).encode(),
                          headers={'Origin': base, 'Content-Type': 'application/json',
                                   'X-SenseFusion-Command': '1', **presentation})
        with urlopen(request, timeout=30) as response:
            body = response.read()
        return json.loads(body), len(body)
    return command


def exercise(base, mission):
    command = command_client(base)

    process = psutil.Process()
    started, peak = perf_counter(), process.memory_info().wset
    start, _ = command('start', mission=mission, paused=True)
    clock = start['playback']['runtime']['mission']['clock_id']
    packets, scans, poll_lengths, assessment_lengths = [], [], [], []
    first = last = None
    command('step')
    command('set_speed', speed=None)
    command('resume')
    for index in range(35):
        packet, length = command('poll')
        status = packet['playback']
        runtime = status['runtime']
        timestamp = runtime['last_timestamp_ns']
        assert runtime['mission']['clock_id'] == clock
        assert runtime['current'] == {}
        assert packet['visualization']['decision_timestamp_ns'] == timestamp
        assert 'display_scan' not in packet['visualization']
        poll_lengths.append(length)
        first = timestamp if first is None else first
        last = timestamp
        peak = max(peak, process.memory_info().wset)
        if status['assessment_due']:
            assessment, length = command('assess')
            report = assessment['assessment']
            assert report['timestamp_ns'] == timestamp and report['mission']['clock_id'] == clock
            spatial = report['visual_spatial']
            assert spatial is not None
            assert (spatial['scenario'] is not None) == (mission == 'demo')
            if spatial['scan']:
                assert spatial['scan']['timestamp_ns'] == timestamp
                scans.append(len(spatial['scan']['points']))
            assessment_lengths.append(length)
            packets.append(assessment)
        else:
            packets.append(packet)
        if index == 16:
            command('request_return')
        if index == 28:
            command('cancel_return')
    duration = (int(last) - int(first)) / 1e9
    wall = perf_counter() - started
    restarted, _ = command('restart', paused=True)
    assert restarted['playback']['runtime']['mission']['clock_id'] != clock
    assert restarted['visualization'] is None
    stopped, _ = command('stop')
    assert stopped['visualization'] is None
    assert scans and max(scans) <= 1024
    return dict(mission=mission, poll_median_bytes=float(np.median(poll_lengths)),
        assessment_p95_bytes=float(np.percentile(assessment_lengths, 95)), maximum_scan_points=max(scans),
        assessed=len(scans), wall_seconds=wall, mission_seconds=duration,
        startup_inclusive_speed=duration / wall, sampled_working_set_mib=peak / (1024 ** 2)), packets


def paused_assessment(base):
    command = command_client(base)
    command('start', mission='demo', paused=True)
    for _ in range(364):
        command('step')
    # Evaluate slightly before the next deadline, then interrupt playback
    # just as an operator can pause while waiting for the next sensor tick.
    command('resume')
    early, _ = command('poll')
    assert int(early['playback']['wait_ns']) > 0
    before, _ = command('pause')
    playback = before['playback']
    runtime = playback['runtime']
    assert runtime['last_timestamp_ns'] == '36300000000'
    for index, compact in enumerate((True, True, False), start=1):
        assessed, _ = command('assess', force=True, compact=compact)
        report = assessed['assessment']
        status = assessed['playback']
        after = status['runtime']
        assert after['state'] == 'paused' and after['elapsed_ns'] == runtime['elapsed_ns']
        assert after['last_timestamp_ns'] == runtime['last_timestamp_ns']
        assert after['processed_ticks'] == runtime['processed_ticks']
        assert report['timestamp_ns'] == runtime['last_timestamp_ns'] and report['mission'] == runtime['mission']
        assert report['assessment_revision'] == playback['assessment_revision']
        assert status['assessment_count'] == playback['assessment_count'] + index
        if index == 1:
            packet = assessed
    data = assessed['assessment']['data']
    original = data['original_route']
    assert original['status'] == 'rejected' and 'current_uncertainty_unacceptable' in original['reasons']
    assert data['original_impact']['status'] == 'unknown'
    assert original['waypoints'] == [] and data['alternative'] is None and data['preferred_candidate'] is None
    assert packet['assessment']['visual_spatial']['routes'][0]['kind'] == original['status']
    return dict(packet=packet, actual_original=original, actual_impact_status=data['original_impact']['status'],
                actual_validation_reasons=data['original_impact']['validation']['reasons'],
                full_assessment_count=status['assessment_count'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--paused-assessment', action='store_true')
    args = parser.parse_args()
    Handler.log_message = lambda *args: None
    def player(mission):
        result = open_player(mission, optimized_playback=True)
        if args.paused_assessment:
            result._clock = lambda: 0  # Reproduce an early poll independent of workstation latency.
        return result
    service = DashboardService(player if args.paused_assessment else partial(open_player, optimized_playback=True))
    results, packets = [], {}
    with DashboardHTTPServer(0, service) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            base = 'http://' + server.authority
            if args.paused_assessment:
                paused = paused_assessment(base)
            else:
                for mission in ('navigation', 'navigation_extended', 'demo'):
                    result, packets[mission] = exercise(base, mission)
                    results.append(result)
                    print(json.dumps(result), flush=True)
        finally:
            server.mission_call(service.close)
            server.shutdown()
            worker.join()
    output = ROOT / 'outputs'
    output.mkdir(exist_ok=True)
    if args.paused_assessment:
        path = output / 'spatial_dashboard_40_paused.json'
        path.write_text(json.dumps(paused, indent=2), encoding='utf-8')
        print(path)
    else:
        (output / 'spatial_dashboard_40_results.json').write_text(json.dumps(results, indent=2), encoding='utf-8')
        (output / 'spatial_dashboard_40_packets.json').write_text(json.dumps(packets), encoding='utf-8')
