"""Single-owner bridge to the existing playback controller; no flight control."""
from pathlib import Path

from .cameras import CameraCache, CameraSettings
from .overlays import frame_overlays
from .visualization import project_incidents, project_tick

ROOT = Path(__file__).resolve().parents[1]
FIRE_CONFIG = ROOT/'config/missions/fire_scene_01.json'
MISSIONS = {
    'demo': ('Industrial disaster demo', 'synthetic', True),
    'fire': ('Recorded fire perception', 'recorded_perception', False),
    'navigation': ('Recorded navigation', 'recorded_navigation', True),
    'navigation_extended': ('Extended recorded navigation', 'recorded_navigation', True),
}


def open_player(key, *, firewatch_backend="opencv_cpu", optimized_playback=False):
    from src.runtime import (PlaybackController, create_simulated_runtime,
                             create_recorded_fire_runtime, create_recorded_navigation_runtime)
    if key == 'demo':
        runtime = create_simulated_runtime(
            ROOT/'config/simulation/industrial_fire_demo_37d.json',
            sensor_config_path=ROOT/'config/simulation/sensors_demo_37d.json')
    elif key == 'fire':
        runtime = create_recorded_fire_runtime(FIRE_CONFIG, include_video=True, firewatch_backend=firewatch_backend,
                                               cache_tick_json=optimized_playback)
    else:
        name = {'navigation': 'newer_college_01',
                'navigation_extended': 'newer_college_extended_12_23'}[key]
        runtime = create_recorded_navigation_runtime(ROOT/f'config/missions/{name}.json')
    return PlaybackController(runtime, bounded_catchup=optimized_playback and key == 'fire')


def exact_json(value):
    from src.runtime import browser_payload
    return browser_payload(value)


class DashboardService:
    """Call only from the serialized mission owner."""
    def __init__(self, factory=open_player, *, camera_settings=CameraSettings(), batch_polling=True):
        self.factory = factory
        self.batch_polling = batch_polling
        self.player = None
        self.selected = None
        self.cameras = CameraCache(camera_settings)
        self._visual_key = self._visual = None

    def catalog(self):
        return [{'id': k, 'label': v[0], 'mode': v[1], 'return_controls': v[2]}
                for k,v in MISSIONS.items()]

    def status(self, *, cameras=False, compact=False, visualization=False):
        status = None if self.player is None else (self.player.status(compact=True) if compact else self.player.status())
        result = {'selected': self.selected, 'playback': exact_json(status)}
        return self._with_cameras(self._with_visual(result, status, compact and visualization), cameras)

    def _with_visual(self, result, status, compact):
        if not compact:
            return result
        live = status['runtime'] if status is not None else {}
        if live.get('current') is None:
            self._visual_key = self._visual = None
        else:
            mission, now = live['mission'], live['last_timestamp_ns']
            key = (mission['mission_id'], mission['clock_id'], now)
            if key != self._visual_key:
                project = getattr(self.player, 'project_published', None)
                projected = None if project is None else project(
                    lambda current: project_tick(current, now, MISSIONS[self.selected][1]))
                self._visual = None if projected is None else exact_json({
                    **projected, **mission, 'decision_timestamp_ns': now})
                self._visual_key = key
        result['visualization'] = self._visual
        return result

    def _with_cameras(self, result, include):
        metadata = None
        if self.selected == 'fire' and (include or self.cameras.mission is not None):
            project = getattr(self.player, 'project_published', None)
            overlays = None if project is None else lambda name, frame: project(
                lambda current: frame_overlays(current, name, frame))
            metadata = self.cameras.project(*self.player.published_video(), encode=include, overlays=overlays)
        else:
            self.cameras.clear()
        if include:
            result['cameras'] = exact_json(metadata)
        return result

    def _reply(self, status, assessment=None, *, cameras=False, compact=False, visualization=False):
        if compact and status['runtime']['current'] is not None:
            status = {**status, 'runtime': {**status['runtime'], 'current': {}}}
        if compact and assessment is not None:
            incidents = {'visual_incidents': project_incidents(assessment['data'], assessment['timestamp_ns'])} if visualization else {}
            assessment = {**assessment, 'data': {}, **incidents}
        result = {'selected': self.selected, 'playback': exact_json(status), 'assessment': exact_json(assessment)}
        return self._with_cameras(self._with_visual(result, status, compact and visualization), cameras)

    def camera_image(self, name, token):
        if self.selected != 'fire':
            return None
        mission, timestamp, _ = self.player.published_video()
        return self.cameras.image(name, token, mission, timestamp)

    def execute(self, command, *, cameras=False, compact=False, visualization=False):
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
        options = dict(cameras=cameras, compact=compact, visualization=visualization)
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
            return self._reply(player.start(paused=command.get('paused',False)), **options)
        if self.player is None:
            raise RuntimeError('Start a mission first')
        p = self.player
        if action == 'assess':
            report = p.assess(force=command.get('force',False))
            status = p.status(compact=True) if compact else p.status()
            # No assessment cache; fail closed if the current envelope changed.
            if report is not None:
                live = status['runtime']
                if (live['state'] not in ('running','paused') or live['current'] is None or
                    live.get('pending_return_control') or report.get('mission') != live['mission'] or
                    report.get('timestamp_ns') != live['last_timestamp_ns'] or
                    report.get('assessment_revision') != status['assessment_revision']):
                    raise ValueError('Assessment no longer matches the current decision')
            return self._reply(status, report, **options)
        if action == 'restart':
            return self._reply(p.restart(paused=command.get('paused',False)), **options)
        if action == 'set_speed':
            if 'speed' not in command:
                raise ValueError('Specify speed (null for unpaced)')
            return self._reply(p.set_speed(command['speed']), **options)
        if action in ('request_return','cancel_return') and not MISSIONS[self.selected][2]:
            raise RuntimeError('Selected mission has no navigation controls')
        if compact and action == 'poll':
            batch = (
                self.batch_polling
                and self.selected == 'fire'
                and not cameras
                and self.cameras.mission is None
            )
            status = p.poll(compact=True, batch=batch)
        else:
            status = getattr(p, action)()
        return self._reply(status, **options)

    def close(self):
        try:
            if self.player is not None:
                self.player.stop()
        finally:
            self.cameras.clear()
