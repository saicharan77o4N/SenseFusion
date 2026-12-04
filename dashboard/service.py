"""Single-owner bridge to the existing playback controller; no flight control."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MISSIONS = {
    'demo': ('Industrial disaster demo', 'synthetic', True),
    'fire': ('Recorded fire perception', 'recorded_perception', False),
    'navigation': ('Recorded navigation', 'recorded_navigation', True),
    'navigation_extended': ('Extended recorded navigation', 'recorded_navigation', True),
}


def open_player(key):
    from src.runtime import (PlaybackController, create_simulated_runtime,
                             create_recorded_fire_runtime, create_recorded_navigation_runtime)
    if key == 'demo':
        runtime = create_simulated_runtime(
            ROOT/'config/simulation/industrial_fire_demo_37d.json',
            sensor_config_path=ROOT/'config/simulation/sensors_demo_37d.json')
    elif key == 'fire':
        runtime = create_recorded_fire_runtime(ROOT/'config/missions/fire_scene_01.json')
    else:
        name = {'navigation': 'newer_college_01',
                'navigation_extended': 'newer_college_extended_12_23'}[key]
        runtime = create_recorded_navigation_runtime(ROOT/f'config/missions/{name}.json')
    return PlaybackController(runtime)


def exact_json(value):
    from src.runtime import browser_payload
    return browser_payload(value)


class DashboardService:
    """Call only from one serialized owner (the HTTP server's main thread)."""
    def __init__(self, factory=open_player):
        self.factory = factory
        self.player = None
        self.selected = None

    def catalog(self):
        return [{'id': k, 'label': v[0], 'mode': v[1], 'return_controls': v[2]}
                for k,v in MISSIONS.items()]

    def status(self):
        return {'selected': self.selected, 'playback': None if self.player is None else
                exact_json(self.player.status())}

    def _reply(self, status, assessment=None):
        return {'selected': self.selected, 'playback': exact_json(status),
                'assessment': exact_json(assessment)}

    def execute(self, command):
        if not isinstance(command, dict):
            raise ValueError('Expected a JSON command object')
        action = command.get('action')
        if not isinstance(action, str):
            raise ValueError('Expected an action string')
        allowed = {'start': {'action', 'mission', 'paused'}, 'restart': {'action', 'paused'},
                   'set_speed': {'action', 'speed'}, 'assess': {'action', 'force'}}
        simple = ('pause','resume','step','stop','poll','request_return','cancel_return')
        if action not in allowed and action not in simple:
            raise ValueError('Unknown action')
        if set(command) - allowed.get(action, {'action'}):
            raise ValueError('Unexpected command fields')
        if action in ('start','restart','assess'):
            flag = 'force' if action == 'assess' else 'paused'
            if type(command.get(flag, False)) is not bool:
                raise ValueError(f'{flag} must be boolean')
        if action == 'start':
            key = command.get('mission')
            if not isinstance(key, str) or key not in MISSIONS:
                raise ValueError('Select a known mission')
            if self.player is not None:
                old = self.player.status()['runtime']
                if old['state'] in ('running','paused'):
                    raise RuntimeError('Stop the active mission before switching')
                if old['cleanup_uncertain']:
                    raise RuntimeError('Previous cleanup is uncertain; restart the dashboard process')
            # Keep the previous owner if construction fails; retain a new owner if start fails.
            player = self.factory(key)
            self.player, self.selected = player, key
            return self._reply(player.start(paused=command.get('paused',False)))
        if self.player is None:
            raise RuntimeError('Start a mission first')
        p = self.player
        if action == 'assess':
            report = p.assess(force=command.get('force',False))
            status = p.status()
            # No assessment cache; fail closed if the current envelope changed.
            if report is not None:
                live = status['runtime']
                if (live['state'] not in ('running','paused') or live['current'] is None or
                    live.get('pending_return_control') or report.get('mission') != live['mission'] or
                    report.get('timestamp_ns') != live['last_timestamp_ns'] or
                    report.get('assessment_revision') != status['assessment_revision']):
                    raise ValueError('Assessment no longer matches the current decision')
            return self._reply(status, report)
        if action == 'restart':
            return self._reply(p.restart(paused=command.get('paused',False)))
        if action == 'set_speed':
            if 'speed' not in command:
                raise ValueError('Specify speed (null for unpaced)')
            return self._reply(p.set_speed(command['speed']))
        if action in ('request_return','cancel_return') and not MISSIONS[self.selected][2]:
            raise RuntimeError('Selected mission has no navigation controls')
        return self._reply(getattr(p,action)())

    def close(self):
        if self.player is not None:
            self.player.stop()
