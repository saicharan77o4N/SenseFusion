"""Single-owner bridge to the existing playback controller; no flight control."""
from pathlib import Path
from src.startup import report_startup

from .cameras import CameraCache, CameraSettings
from .overlays import frame_overlays
from .visualization import project_incidents, project_tick
from .spatial import project_spatial_report, scenario_reference

ROOT = Path(__file__).resolve().parents[1]
FIRE_CONFIG = ROOT/'config/missions/fire_scene_01.json'
DEMO_CONFIG = ROOT/'config/simulation/industrial_fire_demo_37d.json'
MISSIONS = {
    'demo': ('Industrial disaster demo', 'synthetic', True),
    'fire': ('Recorded fire perception', 'recorded_perception', False),
    'navigation': ('Recorded navigation', 'recorded_navigation', True),
    'navigation_extended': ('Extended recorded navigation', 'recorded_navigation', True),
}


def open_player(key, *, firewatch_backend="opencv_cpu", optimized_playback=False,
                simulation_navigation_profile='dense_plane'):
    from src.runtime import (PlaybackController, create_simulated_runtime,
                             create_recorded_fire_runtime, create_recorded_navigation_runtime)
    if key == 'demo':
        runtime = create_simulated_runtime(
            DEMO_CONFIG, sensor_config_path=ROOT/'config/simulation/sensors_demo_37d.json',
            navigation_profile=simulation_navigation_profile, display_scan_limit=1024)
    elif key == 'fire':
        runtime = create_recorded_fire_runtime(FIRE_CONFIG, include_video=True, firewatch_backend=firewatch_backend,
                                               cache_tick_json=optimized_playback)
    else:
        name = {'navigation': 'newer_college_01',
                'navigation_extended': 'newer_college_extended_12_23'}[key]
        runtime = create_recorded_navigation_runtime(ROOT/f'config/missions/{name}.json', display_scan_limit=1024)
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
        self._scenario = None
        self._incident_archive = None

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

    def _reply(self, status, assessment=None, *, cameras=False, compact=False, visualization=False,
               assessment_error=None):
        live = status['runtime']
        if self._incident_archive is not None and (
                live['mission'] != self._incident_archive['mission'] or live['current'] is None):
            self._incident_archive = None
        if compact and status['runtime']['current'] is not None:
            status = {**status, 'runtime': {**status['runtime'], 'current': {}}}
        if compact and assessment is not None:
            views = {}
            if visualization:
                data, now = assessment['data'], assessment['timestamp_ns']
                if self.selected == 'demo' and self._scenario is None:
                    self._scenario = scenario_reference(DEMO_CONFIG)
                views['visual_incidents'] = project_incidents(data, now)
                if views['visual_incidents'] is not None and views['visual_incidents']['total'] > 24:
                    self._incident_archive = assessment
                else:
                    self._incident_archive = None
                views['visual_spatial'] = project_spatial_report(data, now, assessment['mission'],
                                                                self._scenario if self.selected == 'demo' else None)
            assessment = {**assessment, 'data': {}, **views}
        result = {'selected': self.selected, 'playback': exact_json(status), 'assessment': exact_json(assessment)}
        if assessment_error is not None:
            result['assessment_error'] = assessment_error
        return self._with_cameras(self._with_visual(result, status, compact and visualization), cameras)

    def camera_image(self, name, token):
        if self.selected != 'fire':
            return None
        mission, timestamp, _ = self.player.published_video()
        return self.cameras.image(name, token, mission, timestamp)

    def sensor_action_history(self):
        if self.player is None:
            return {'mission': None, 'history_version': 0, 'actions': []}
        return exact_json(self.player.sensor_action_history())

    def incident_page(self, clock_id, timestamp, revision, offset):
        archive = self._incident_archive
        if (archive is None or archive['mission']['clock_id'] != clock_id or archive['timestamp_ns'] != timestamp
                or archive['assessment_revision'] != revision):
            raise RuntimeError('The requested incident assessment was replaced')
        return exact_json(project_incidents(archive['data'], timestamp, offset=offset))

    def execute(self, command, *, cameras=False, compact=False, visualization=False):
        if not isinstance(command, dict):
            raise ValueError('Expected a JSON command object')
        action = command.get('action')
        if not isinstance(action, str):
            raise ValueError('Expected an action string')
        allowed = {'start': {'action', 'mission', 'paused'}, 'restart': {'action', 'paused'},
                   'set_speed': {'action', 'speed'}, 'assess': {'action', 'force'},
                   'sensor_override': {'action', 'command_id', 'mission_id', 'clock_id',
                                       'expected_revision', 'operation', 'sensors'}}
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
            report_startup('Validating mission configuration')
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
        if action == 'sensor_override':
            required = allowed[action] - {'sensors'}
            if not required.issubset(command):
                raise ValueError('Sensor override requires command ID, mission, clock, revision and operation')
            arguments = {key: command[key] for key in required - {'action'}}
            return self._reply(p.sensor_override(**arguments, sensors=command.get('sensors'), compact=compact), **options)
        if action == 'assess':
            force = command.get('force', False)
            report = p.assess(force=force)
            status = p.status(compact=True) if compact else p.status()
            # No assessment cache; fail closed if the current envelope changed.
            if report is not None:
                live = status['runtime']
                if (live['state'] not in ('running','paused') or live['current'] is None or
                    live.get('pending_return_control') or report.get('mission') != live['mission'] or
                    report.get('timestamp_ns') != live['last_timestamp_ns'] or
                    report.get('assessment_revision') != status['assessment_revision']):
                    raise ValueError('Assessment no longer matches the current decision')
            error = None
            if force and report is None:
                errors = status['runtime']['errors']
                error = next((entry['message'] for entry in reversed(errors) if entry['stage'] == 'assess'), None)
                if error is None:
                    error = {
                        'unpublished_decision_staged': 'The source has a staged decision. Single step or resume to publish it, then assess again.',
                        'return_control_pending': 'Apply the queued return control by single stepping or resuming first.',
                        'no_live_decision': 'There is no live published decision to assess.',
                    }.get(status.get('assessment_blocked_reason'), 'The runtime did not produce an assessment.')
            return self._reply(status, report, assessment_error=error, **options)
        if action == 'restart':
            report_startup('Closing previous run and reopening its source')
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
