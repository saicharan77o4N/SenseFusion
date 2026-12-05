import unittest
from unittest.mock import patch

from dashboard.service import DashboardService, open_player
from src.runtime import MissionDefinition, MissionMode, MissionRuntime, MissionSample, PlaybackController
from src.runtime.sensor_controls import HISTORY_LIMIT, SENSORS
from tests.test_recorded_fire_source import Sequence
from tests.test_recorded_navigation_source import EXTENDED, frame


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.service = DashboardService(lambda key: open_player(key, simulation_navigation_profile='baseline'))
        self.addCleanup(self.service.close)
        self.send('start', mission='demo', paused=True)
        self.send('step')

    def send(self, action, **args):
        return self.service.execute(dict(action=action, **args))

    def override(self, operation, sensors=None, **fields):
        status = self.service.status()['playback']
        revision = status['sensor_controls']['revision']
        mission = status['runtime']['mission']
        args = dict(command_id=f'cmd-{revision}', expected_revision=revision,
                    operation=operation, sensors=sensors, mission_id=mission['mission_id'], clock_id=mission['clock_id'])
        return self.send('sensor_override', **{**args, **fields})['playback']

    def step(self):
        runtime = self.send('step')['playback']['runtime']
        self.assertEqual(runtime['state'], 'paused', runtime['errors'])
        return runtime['current']

    def test_individual_dropouts_and_recovery(self):
        for sensor in SENSORS:
            with self.subTest(sensor=sensor):
                initial = self.service.status()['playback']['runtime']
                queued = self.override('disable', [sensor])
                self.assertEqual(queued['runtime'], initial)
                self.assertEqual(queued['sensor_controls']['requested'], [sensor])
                self.assertEqual(queued['sensor_controls']['effective'], [])
                data = self.step()
                self.assertIsNone(data['sensor_deliveries'][sensor]['measurement_id'])
                self.assertEqual(data['sensor_deliveries'][sensor]['status'], 'unavailable')
                for event in data['rescue_events']:
                    if event['information_kind'] == 'observed':
                        self.assertNotIn(sensor, [e['modality'] for e in event['evidence']])
                if sensor == 'gps':
                    self.assertTrue(data['return_requested'])
                self.override('restore', [sensor])
                restored = self.step()
                # Every stream resumes only on its own next eligible delivery.
                for _ in range(5):
                    if restored['sensor_deliveries'][sensor]['measurement_id'] is not None:
                        break
                    restored = self.step()
                self.assertIsNotNone(restored['sensor_deliveries'][sensor]['measurement_id'])

    def test_bulk_atomic_outage_abstention_and_new_segment(self):
        for _ in range(7):
            initial = self.step()
        segment = initial['navigation']['state']['segment']
        self.assertIsNotNone(initial['navigation']['state']['position_m'])
        with self.assertRaises(ValueError):
            self.override('disable', ['gps', 'bad'])
        self.assertEqual(self.service.sensor_action_history()['actions'], [])
        self.override('disable_all')
        down = self.step()
        self.assertIsNone(down['navigation']['state']['position_m'])
        self.assertIsNone(down['spatial_reference'])
        self.assertEqual({k for k, v in down['sensor_deliveries'].items() if v['measurement_id'] is None}, set(SENSORS))
        self.assertTrue(all(event['information_kind'] == 'unknown' for event in down['rescue_events']))
        missing = down['observations'][0]['missing']['reconstructions']
        self.assertTrue(missing)
        self.assertTrue(all(row['kind'] == 'unknown' for row in missing))
        assessment = self.send('assess', force=True)['assessment']['data']
        self.assertIsNone(assessment['preferred_candidate'])
        self.assertIsNone(assessment['display_scan'])
        self.override('restore_all')
        recovered = self.step()
        self.assertEqual(self.service.status()['playback']['sensor_controls']['effective'], [])
        self.assertTrue(any(row['state'] in ('recovering', 'unavailable') for row in
                            recovered['observations'][0]['recovery']['observations']))
        for _ in range(20):
            recovered = self.step()
            if recovered['navigation']['state']['position_m'] is not None:
                break
        state = recovered['navigation']['state']
        self.assertIsNotNone(state['position_m'])
        if state['segment'] == segment:
            self.assertNotEqual(state['position_frame'], initial['navigation']['state']['position_frame'])

    def test_overlap_and_assessment_unchanged_while_pending(self):
        for _ in range(30):
            self.step()
        old = self.send('assess', force=True)['assessment']
        queued = self.override('disable', ['rgb'])
        repeated = self.send('assess', force=True)['assessment']
        self.assertEqual(old, repeated)
        self.assertEqual(queued['sensor_controls']['scheduled'], {'rgb': 'blackout'})
        self.assertIsNone(self.step()['sensor_deliveries']['rgb']['measurement_id'])
        self.override('restore', ['rgb'])
        self.assertEqual(self.step()['sensor_deliveries']['rgb']['status'], 'blackout')
        self.assertEqual(self.service.status()['playback']['sensor_controls']['scheduled'], {'rgb': 'blackout'})

    def test_retry_revision_restart_and_bounded_history(self):
        first = self.override('disable', ['gps'])
        record = first['sensor_action']
        retry = self.override('disable', ['gps'], command_id=record['command_id'], expected_revision=0)
        self.assertEqual(retry['sensor_action'], record)
        for fields in (dict(expected_revision=0), dict(clock_id='old'), dict(mission_id='other')):
            with self.assertRaises(RuntimeError):
                self.override('restore', ['gps'], **fields)
        self.assertEqual(self.override('disable', ['gps'])['sensor_action']['status'], 'no_change')
        self.step()
        self.assertEqual(self.service.sensor_action_history()['actions'][-1]['status'], 'applied')
        for _ in range(HISTORY_LIMIT):
            self.override('disable', ['gps'])
        self.assertEqual(len(self.service.sensor_action_history()['actions']), HISTORY_LIMIT)
        with self.assertRaises(RuntimeError):
            self.override('disable', ['gps'], command_id=record['command_id'], expected_revision=0)
        previous_clock = first['runtime']['mission']['clock_id']
        new = self.send('restart', paused=True)['playback']
        self.assertNotEqual(new['runtime']['mission']['clock_id'], previous_clock)
        self.assertEqual(new['sensor_controls']['requested'], [])
        self.assertEqual(self.service.sensor_action_history()['actions'], [])
        with self.assertRaises(RuntimeError):
            self.override('disable', ['gps'], clock_id=previous_clock)

    def test_overlapping_pending_commands_reconcile_individual_sensors(self):
        self.override('disable', ['rgb', 'thermal'])
        self.override('restore', ['rgb'])
        self.step()
        actions = self.service.sensor_action_history()['actions']
        self.assertEqual(actions[1]['superseded_sensors'], ['rgb'])
        self.assertEqual(actions[1]['status'], 'applied')
        self.assertEqual(self.service.status()['playback']['sensor_controls']['effective'], ['thermal'])
        self.override('restore', ['thermal'])
        self.send('stop')
        self.assertEqual(self.service.sensor_action_history()['actions'][0]['status'], 'not_applied')

    def test_extended_recording_rejects_absent_gps_and_drops_recorded_stream(self):
        self.send('stop')
        cfg = dict(mission_type='navigation', mission_id=EXTENDED, provenance='fixture',
                   paths={'lidar_manifest': 'lidar.json', 'imu': 'imu.csv'})
        with (patch('src.runtime.navigation_source.load_config', return_value=cfg),
              patch('src.runtime.navigation_source.build_pipeline',
                    return_value=Sequence(frame(i, gps=False) for i in range(4)))):
            self.send('start', mission='navigation_extended', paused=True)
        before = self.step()
        with self.assertRaises(ValueError):
            self.override('disable', ['lidar', 'gps'])
        self.assertEqual(self.service.sensor_action_history()['actions'], [])
        self.override('disable_all')
        down = self.step()
        self.assertIsNone(down['scan'])
        self.assertIsNone(down['navigation']['state']['position_m'])
        self.override('restore_all')
        recovered = self.step()
        self.assertGreater(recovered['timestamp_ns'], before['timestamp_ns'])
        self.assertIsNotNone(recovered['scan'])


class BoundarySource:
    controllable_sensors = ('rgb',)

    def __init__(self, mission):
        self.mission = mission
        self.time = -100_000_000
        self.disabled = frozenset()

    def advance(self):
        self.time += 100_000_000
        return MissionSample(self.mission, self.time, {'rgb': 'rgb' not in self.disabled})

    def set_operator_overrides(self, disabled):
        self.disabled = disabled

    def assess(self, sample):
        return sample

    def close(self):
        pass


class PlaybackBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.time = 0
        self.player = PlaybackController(MissionRuntime(MissionDefinition('fire', MissionMode.RECORDED_PERCEPTION),
            BoundarySource, assessment_interval_ns=10_000_000_000), bounded_catchup=True, clock=lambda: self.time)
        self.identity = self.player.start()['runtime']['mission']
        self.player.poll()
        self.player.assess(force=True)

    def command(self, operation, revision):
        return self.player.sensor_override(mission_id=self.identity['mission_id'], clock_id=self.identity['clock_id'],
            command_id=f'command-{revision}', operation=operation, expected_revision=revision, sensors=['rgb'])

    def test_optimized_batch_stops_on_transition(self):
        self.player.set_speed(None)
        self.assertEqual(self.player.poll(batch=True, compact=True)['runtime']['processed_ticks'], 5)
        self.command('disable', 0)
        packet = self.player.poll(batch=True, compact=True)
        self.assertEqual(packet['runtime']['processed_ticks'], 6)
        self.assertEqual(packet['sensor_controls']['effective'], ['rgb'])
        self.assertFalse(self.player.status()['runtime']['current']['rgb'])
        self.assertEqual(self.player.poll(batch=True, compact=True)['runtime']['processed_ticks'], 10)

    def test_command_does_not_rewrite_an_acquired_staged_tick(self):
        self.player.poll()
        self.assertEqual(self.player.status()['assessment_blocked_reason'], 'unpublished_decision_staged')
        self.command('disable', 0)
        self.player.pause()
        first = self.player.step()
        self.assertTrue(first['runtime']['current']['rgb'])
        self.assertEqual(first['sensor_controls']['effective'], [])
        self.assertIsNotNone(self.player.assess(force=True))
        second = self.player.step()
        self.assertFalse(second['runtime']['current']['rgb'])
        self.assertEqual(second['sensor_controls']['effective'], ['rgb'])


if __name__ == '__main__':
    unittest.main()
