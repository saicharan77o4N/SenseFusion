"""Single-owner bridge to the existing playback controller; no flight control."""
from pathlib import Path
import re
from src.startup import report_startup

from .cameras import CameraCache, CameraSettings
from .overlays import frame_overlays
from .visualization import project_incidents, project_tick
from .spatial import project_spatial_report, scenario_reference
from src.runtime.imported_rgb import IMPORT_ID, STORE, manifest

ROOT = Path(__file__).resolve().parents[1]
IGNITE_END_NS = 75_000_000_000
FIRE_CONFIG = ROOT/'config/missions/fire_scene_01.json'
DEMO_CONFIG = ROOT/'config/simulation/industrial_fire_demo_37d.json'
MISSIONS = {
    'demo': ('Industrial disaster demo', 'synthetic', True),
    'ignite': ('IGNITE — Hybrid fire-response drone', 'hybrid', True),
    'return_validation': ('Simulated return validation · surveyed corridor', 'synthetic', True),
    'fire': ('Recorded fire perception', 'recorded_perception', False),
    'navigation': ('Recorded navigation', 'recorded_navigation', True),
    'navigation_extended': ('Extended recorded navigation', 'recorded_navigation', True),
}


def open_player(key, *, firewatch_backend="opencv_cpu", optimized_playback=False, ignite_mode='interactive',
                simulation_navigation_profile='dense_plane'):
    from src.runtime import (PlaybackController, create_simulated_runtime,
                             create_recorded_fire_runtime, create_recorded_navigation_runtime)
    if key == 'ignite':
        from src.runtime.ignite_source import create_ignite_runtime
        runtime = create_ignite_runtime(firewatch_backend=firewatch_backend, automated=ignite_mode == 'automated')
    elif key == 'return_validation':
        from src.runtime.return_validation_source import create_return_validation_runtime
        runtime = create_return_validation_runtime()
    elif key == 'demo':
        runtime = create_simulated_runtime(
            DEMO_CONFIG, sensor_config_path=ROOT/'config/simulation/sensors_demo_37d.json',
            navigation_profile=simulation_navigation_profile, display_scan_limit=1024)
    elif key == 'fire':
        runtime = create_recorded_fire_runtime(FIRE_CONFIG, include_video=True, firewatch_backend=firewatch_backend,
                                               cache_tick_json=optimized_playback)
    elif IMPORT_ID.fullmatch(key):
        from src.runtime.imported_rgb import create_imported_runtime
        runtime = create_imported_runtime(key, firewatch_backend=firewatch_backend)
    else:
        name = {'navigation': 'newer_college_01',
                'navigation_extended': 'newer_college_extended_12_23'}[key]
        runtime = create_recorded_navigation_runtime(ROOT/f'config/missions/{name}.json', display_scan_limit=1024)
    return PlaybackController(runtime, bounded_catchup=optimized_playback and key in ('fire', 'ignite'),
                              catchup_floor_percent=25 if key == 'ignite' else 80)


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
        self.ignite_mode = None
        self.cameras = CameraCache(camera_settings)
        self._visual_key = self._visual = None
        self._scenario = None
        self._incident_archive = None
        self._final_camera_input = None
        self._historical_cameras = None
        self._observation_events = {}
        self._observation_clock = None
        self._manual_return = False

    def catalog(self):
        items = [{'id': k, 'label': v[0], 'mode': v[1], 'return_controls': v[2]}
                 for k,v in MISSIONS.items()]
        for folder in sorted(STORE.glob('import_*'))[:256]:
            try:
                row, video = manifest(folder.name)
                if video.is_file():
                    items.append(dict(id=folder.name, label=row['name'], mode='recorded_perception', return_controls=False))
            except (OSError, KeyError, ValueError, TypeError):
                continue
        return items

    def status(self, *, cameras=False, compact=False, visualization=False):
        status = None if self.player is None else (self.player.status(compact=True) if compact else self.player.status())
        result = {'selected': self.selected, 'playback': exact_json(status)}
        return self._with_cameras(self._with_visual(result, status, compact and visualization), cameras)

    def _seek_reason(self, playback):
        if self.selected != 'ignite':
            return 'Seeking is available during IGNITE exploration.'
        runtime = playback['runtime']
        if runtime['state'] not in ('running', 'paused', 'completed'):
            return 'Start the mission to seek.'
        if self._manual_return or (playback.get('sensor_controls') or {}).get('revision', 0):
            return 'Restart to seek after manual sensor or return commands. Restart clears those commands.'
        if runtime['state'] != 'completed' and int(runtime.get('elapsed_ns') or 0) >= IGNITE_END_NS:
            return 'Seeking is unavailable during active emergency return.'
        return None

    def _with_visual(self, result, status, compact):
        if not compact:
            return result
        live = status['runtime'] if status is not None else {}
        if live.get('current') is None:
            identity = live.get('mission') or {}
            expected = (identity.get('mission_id'), identity.get('clock_id'), live.get('last_timestamp_ns'))
            if not (self.selected in ('ignite', 'return_validation') and live.get('state') == 'completed'
                    and self._visual_key == expected):
                self._visual_key = self._visual = None
        else:
            mission, now = live['mission'], live['last_timestamp_ns']
            key = (mission['mission_id'], mission['clock_id'], now)
            if key != self._visual_key:
                project = getattr(self.player, 'project_published', None)
                projected = None if project is None else project(lambda current: self._project_tick(current, now, mission))
                self._visual = None if projected is None else exact_json({
                    **projected, **mission, 'decision_timestamp_ns': now})
                self._visual_key = key
        result['visualization'] = self._visual
        return result

    def _project_tick(self, current, now, mission):
        projection = project_tick(current, now, MISSIONS.get(self.selected, (None, 'recorded_perception'))[1])
        if self.selected != 'ignite':
            return projection
        self._record_observations(current, mission['clock_id'])
        projection['observation_events'] = sorted(self._observation_events.values(),
                                                  key=lambda row: row['timestamp_ns'], reverse=True)
        return projection

    def _record_observations(self, current, clock):
        if self._observation_clock != clock:
            self._observation_events.clear()
            self._observation_clock = clock
        for row in current.get('rescue_events', ()):
            if row['information_kind'] != 'observed' or row.get('location') is not None:
                continue
            for evidence in row['evidence']:
                if (evidence['modality'] not in ('rgb', 'thermal') or evidence.get('cached')
                        or evidence['polarity'] != 'positive'):
                    continue
                identity = evidence['evidence_id']
                self._observation_events.setdefault(identity, dict(
                    id=identity, kind=row['kind'], timestamp_ns=evidence['source_timestamp_ns'],
                    sensor=evidence['sensor_id'], detector=evidence['detector'], confidence=evidence.get('model_score'),
                    measurement=evidence.get('measurement_id')))
        while len(self._observation_events) > 96:
            del self._observation_events[next(iter(self._observation_events))]

    def _seek_tick(self, mission, timestamp, current, frames):
        self._record_observations(current, mission.clock_id)
        if timestamp == IGNITE_END_NS - 100_000_000:
            self._final_camera_input = mission, timestamp, frames

    def _with_cameras(self, result, include):
        if self.selected == 'ignite' and result.get('playback'):
            result['seek_reason'] = self._seek_reason(result['playback'])
        if self.selected == 'ignite':
            result['ignite_mode'] = self.ignite_mode
        metadata = None
        self.cameras.thermal_hold_ns = 1_500_000_000 if self.selected == 'ignite' else None
        live = (result.get('playback') or {}).get('runtime') or {}
        if self.selected == 'ignite':
            identity = live.get('mission') or {}
            clock = identity.get('clock_id')
            elapsed = int(live.get('elapsed_ns') or 0)
            if elapsed < IGNITE_END_NS or live['state'] not in ('running', 'paused', 'completed'):
                self._historical_cameras = None
                self._final_camera_input = None
                if elapsed >= IGNITE_END_NS - 100_000_000 and live['state'] in ('running', 'paused'):
                    self._final_camera_input = self.player.published_video()
            elif self._historical_cameras is None or self._historical_cameras['clock_id'] != clock:
                source = self._final_camera_input
                self._final_camera_input = None
                self.cameras.clear()
                if source and source[0] and source[0].clock_id == clock:
                    self._historical_cameras = self.cameras.project(source[0], IGNITE_END_NS, source[2], encode=True)
                else:
                    self._historical_cameras = {**identity, 'decision_timestamp_ns': IGNITE_END_NS,
                        'refresh_after_ns': None, 'feeds': {name: {'status': 'unavailable', 'frame': None}
                                                             for name in ('rgb', 'thermal')}}
                self._historical_cameras['historical'] = True
        else:
            self._historical_cameras = self._final_camera_input = None
        if self._historical_cameras is not None:
            metadata = self._historical_cameras
        elif (self.selected in ('fire', 'ignite') or IMPORT_ID.fullmatch(self.selected or '')) and (include or self.cameras.mission is not None):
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
                scenario = None
                if self.selected in ('demo', 'ignite'):
                    if self._scenario is None or self._scenario[0] != self.selected:
                        path = DEMO_CONFIG if self.selected == 'demo' else ROOT/'config/simulation/ignite_navigation_43.json'
                        self._scenario = self.selected, scenario_reference(path, footage_aligned=self.selected == 'ignite')
                    scenario = self._scenario[1]
                views['visual_incidents'] = project_incidents(data, now)
                if views['visual_incidents'] is not None and views['visual_incidents']['total'] > 24:
                    self._incident_archive = assessment
                else:
                    self._incident_archive = None
                views['visual_spatial'] = project_spatial_report(data, now, assessment['mission'],
                                                                scenario)
            assessment = {**assessment, 'data': {}, **views}
        result = {'selected': self.selected, 'playback': exact_json(status), 'assessment': exact_json(assessment)}
        if assessment_error is not None:
            result['assessment_error'] = assessment_error
        return self._with_cameras(self._with_visual(result, status, compact and visualization), cameras)

    def camera_image(self, name, token):
        if self.selected not in ('fire', 'ignite') and not IMPORT_ID.fullmatch(self.selected or ''):
            return None
        if self._historical_cameras is not None:
            return self.cameras.image(name, token, self.cameras.mission, IGNITE_END_NS)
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
        allowed = {'start': {'action', 'mission', 'paused', 'ignite_mode'}, 'restart': {'action', 'paused'},
                   'set_speed': {'action', 'speed'}, 'assess': {'action', 'force'},
                   'seek': {'action', 'target_ns', 'clock_id'},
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
            if not isinstance(key, str) or key not in {mission['id'] for mission in self.catalog()}:
                raise ValueError('Select a known mission')
            mode = command.get('ignite_mode', 'interactive') if key == 'ignite' else None
            if ('ignite_mode' in command and key != 'ignite') or (key == 'ignite' and mode not in ('interactive', 'automated')):
                raise ValueError('IGNITE mode must be interactive or automated and applies only to IGNITE')
            if self.player is not None:
                old = self.player.status()['runtime']
                if old['state'] in ('running','paused'):
                    raise RuntimeError('Stop the active mission before switching')
                if old['cleanup_uncertain']:
                    raise RuntimeError('Previous cleanup is uncertain; restart the dashboard process')
            # Keep the previous owner if construction fails; retain a new owner if start fails.
            player = self.factory(key, ignite_mode=mode) if mode == 'automated' else self.factory(key)
            self.player, self.selected = player, key
            self.ignite_mode = mode
            self._manual_return = False
            return self._reply(player.start(paused=command.get('paused',False)), **options)
        if self.player is None:
            raise RuntimeError('Start a mission first')
        p = self.player
        if action == 'seek':
            target = command.get('target_ns')
            if not isinstance(target, str) or not re.fullmatch(r'(0|[1-9][0-9]{0,10})', target) or int(target) > IGNITE_END_NS:
                raise ValueError('Seek target must be within the recorded exploration (0–75 seconds)')
            status = p.status(compact=True)
            if (status['runtime']['mission'] or {}).get('clock_id') != command.get('clock_id'):
                raise RuntimeError('Mission clock changed. Refresh before seeking.')
            reason = self._seek_reason(status)
            if reason:
                raise RuntimeError(reason)
            report_startup('Restoring mission state from recorded measurements')
            self.cameras.ignite_rgb_overlays.clear()
            result = p.seek(int(target), publish=self._seek_tick)
            if not compact:
                result['runtime'] = p.status()['runtime']
            return self._reply(result, **options)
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
            self._manual_return = False
            return self._reply(p.restart(paused=command.get('paused',False)), **options)
        if action == 'set_speed':
            if 'speed' not in command:
                raise ValueError('Specify speed (null for unpaced)')
            return self._reply(p.set_speed(command['speed']), **options)
        if action in ('request_return','cancel_return') and not MISSIONS.get(self.selected, (None, None, False))[2]:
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
            if action in ('request_return', 'cancel_return'):
                self._manual_return = True
        return self._reply(status, **options)

    def close(self):
        try:
            if self.player is not None:
                self.player.stop()
        finally:
            self.cameras.clear()
