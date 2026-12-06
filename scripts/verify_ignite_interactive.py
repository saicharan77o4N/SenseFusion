"""Exercise the real IGNITE operator demonstration through the dashboard service."""
import json
from pathlib import Path
import sys

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dashboard.service import DashboardService


def verify():
    cv2.setNumThreads(4)
    service = DashboardService()
    sequence = {}
    serial = 0

    def command(action, **options):
        return service.execute(dict(action=action, **options), compact=True, visualization=True)

    def capture(name, packet):
        visual = packet['visualization']
        assert packet['ignite_mode'] == 'interactive'
        assert not packet['playback']['sensor_controls']['scheduled']
        rows = {row['modality']: row for row in visual['sensors'] if row['source'] != 'unavailable'}
        sequence[name] = dict(timestamp_ns=visual['decision_timestamp_ns'], sensors=rows,
                              navigation=visual['navigation'], inferred=[row for row in visual['missing']
                                                                         if row['kind'] == 'inferred'])
        return rows

    def override(packet, operation, *sensors):
        nonlocal serial
        serial += 1
        clock = packet['playback']['runtime']['mission']
        control = packet['playback']['sensor_controls']
        reply = command('sensor_override', operation=operation, command_id=f'verify-{serial}',
                        mission_id=clock['mission_id'], clock_id=clock['clock_id'],
                        expected_revision=control['revision'], **({'sensors': list(sensors)} if sensors else {}))
        assert reply['playback']['runtime']['last_timestamp_ns'] == packet['playback']['runtime']['last_timestamp_ns']
        assert reply['playback']['sensor_controls']['effective'] == control['effective']
        return reply

    try:
        command('start', mission='ignite', paused=True)
        for _ in range(31):
            packet = command('step')
        rows = capture('initial delivery', packet)
        assert all(row['source_timestamp_ns'] is not None for row in rows.values())
        assert sequence['initial delivery']['inferred'], 'Expected smoke-supported qualitative inference'
        packet = override(packet, 'disable', 'rgb')
        packet = command('step')
        rows = capture('RGB disconnected', packet)
        assert rows['rgb']['availability'] == 'unavailable' and rows['thermal']['reliability'] > 0
        packet = override(packet, 'disable', 'thermal')
        packet = command('step')
        rows = capture('both cameras disconnected', packet)
        assert all(rows[name]['availability'] == 'unavailable' for name in ('rgb', 'thermal'))
        assert not any(item['eligible'] and (item['weight'] or 0) > 0
                       for task in packet['visualization']['fusion'] for item in task['contributions'])
        packet = override(packet, 'restore_all')
        packet = command('step')
        assert capture('camera recovery starts', packet)['rgb']['recovery'] == 'recovering'
        for _ in range(40):
            packet = command('step')
        rows = capture('camera recovery passes', packet)
        assert all(rows[name]['eligibility'] == 'eligible' and rows[name]['recovery_factor'] == 1
                   for name in ('rgb', 'thermal'))
        command('set_speed', speed=None)
        packet = command('resume')
        packet = override(packet, 'disable', 'gps')
        packet = command('poll')
        assert capture('GPS disconnected during playback', packet)['gps']['availability'] == 'unavailable'
        assert packet['visualization']['navigation']['mode'] == 'lidar_only'
        packet = override(packet, 'disable', 'lidar')
        packet = command('poll')
        capture('GPS and LiDAR disconnected', packet)
        assert packet['visualization']['navigation']['position'] is None
        packet = override(packet, 'restore_all')
        for _ in range(22):
            packet = command('poll')
        rows = capture('navigation recovery passes', packet)
        assert packet['visualization']['navigation']['position'] is not None
        assert all(rows[name]['recovery_factor'] == 1 for name in ('gps', 'lidar'))
        override(packet, 'disable', 'imu')
        packet = command('poll')
        assert capture('IMU disconnected', packet)['imu']['availability'] == 'unavailable'
        override(packet, 'restore', 'imu')
        for _ in range(22):
            packet = command('poll')
        assert capture('IMU recovery passes', packet)['imu']['recovery_factor'] == 1
        return sequence
    finally:
        service.close()


if __name__ == '__main__':
    result = verify()
    output = Path('outputs/ignite_interactive_verification.json')
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(output)
