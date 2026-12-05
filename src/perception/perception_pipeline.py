"""Causal composition of existing fire-mission acquisition and detectors."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import partial
import json
import math
from pathlib import Path
import time
from types import SimpleNamespace

import numpy as np

from src.acquisition.audio_sensor import AudioSelection, AudioSensor
from src.sensor_health import SensorHealthMonitor, ReliabilityScorer, ReliabilityReport
from src.startup import report_startup
from .rgb_detector import RGBDetector
from .fire_detector import FireDetector
from .thermal_detector import ThermalDetector
from .environment_detector import EnvironmentDetector
from .acoustic_perception import AcousticPerception
from .speech_detector import SpeechDetector


from .observation import ComponentResult, PerceptionObservation

class PerceptionPipeline:
    """Own one mission replay and independent, bounded detector state per replay.

    Only one speech task can be running; new windows are dropped while busy.
    Closing waits for that task before closing its audio reader. Any final
    speech result is available in ``final_speech_result`` after exhaustion or
    close; it is evaluated at the last decision time. ReplayEngine can
    pair a slightly later frame within tolerance, so the decision timestamp is
    the latest adjusted frame time, not necessarily its grouping timestamp.
    """
    def __init__(self, mission, config_path=None, *, detectors=None, ast_audio=None, speech_audio=None, health_monitor=None, reliability_scorer=None, failure_injector=None, firewatch_backend="opencv_cpu"):
        root = Path(__file__).resolve().parents[2]
        path = Path(config_path) if config_path else root / 'config/perception_pipeline.json'
        cfg = json.loads(path.read_text(encoding='utf-8'))
        if cfg.get('schema_version') != 1:
            raise ValueError('Unsupported perception pipeline configuration')
        self.enabled = cfg['enabled']; self.rates = cfg['rates_hz']
        if set(self.enabled) != {'person','fire','thermal','environment','acoustic','speech'} or any(type(v) is not bool for v in self.enabled.values()):
            raise ValueError('Invalid enabled detector settings')
        if set(self.rates) != {'person','fire','thermal','yamnet','ast'} or any(isinstance(v, bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or v <= 0 for v in self.rates.values()):
            raise ValueError('Invalid inference rates')
        self.speech_max_age = cfg['speech_max_result_age_seconds']
        context = cfg['speech_context_seconds']
        if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or v<=0 for v in (self.speech_max_age,context)):
            raise ValueError('Invalid speech context or maximum age')
        self.mission = mission; self._closed = False; self._close_error = None; self._last_time = None
        self._next_input = None
        self._input_eof = False
        try:
            if health_monitor is None:
                health_path = root / 'config/sensor_health.json'
                health_config = json.loads(health_path.read_text(encoding='utf-8'))
                if health_config.pop('schema_version', None) != 1 or not isinstance(health_config.pop('description', None), str):
                    raise ValueError('Unsupported sensor health configuration')
                health_monitor = SensorHealthMonitor.from_mapping(health_config)
            if reliability_scorer is None:
                reliability_scorer = ReliabilityScorer.from_file()
        except BaseException:
            mission.close()
            raise
        self.health_monitor = health_monitor
        self.reliability_scorer = reliability_scorer
        self.failure_injector = failure_injector
        self.injection_state = None
        self._audio_generation = 0
        self._future_generation = 0
        self._future_start = None
        self._future_identity = None
        self._future_revision = None
        self._last_yam = None; self._future = None; self._future_time = None
        self._executor = None; self._ast_audio = ast_audio; self._speech_audio = speech_audio
        self._reader_errors = {}; self.final_speech_result = None
        self._detectors = {}; self._load_errors = {}
        supplied = detectors or {}
        try:
            fire_factory = FireDetector if firewatch_backend == "opencv_cpu" else partial(FireDetector, backend=firewatch_backend)
            for name, factory in (('person',RGBDetector),('fire',fire_factory),('thermal',ThermalDetector),('environment',EnvironmentDetector),('acoustic',AcousticPerception),('speech',SpeechDetector)):
                if not self.enabled[name]: continue
                report_startup('Initializing ' + {'person': 'person detection', 'fire': 'FireWatch',
                    'thermal': 'thermal analysis', 'environment': 'environment rules',
                    'acoustic': 'acoustic models', 'speech': 'speech analysis'}[name])
                try:
                    obj = supplied[name] if name in supplied else factory()
                    if obj is None: raise ValueError('Detector unavailable')
                    self._detectors[name] = obj
                except Exception as exc:
                    self._load_errors[name] = f'{type(exc).__name__}: {exc}'
            for name in ('person','fire','thermal'):
                if name in self._detectors:
                    self._detectors[name].interval = 1 / self.rates[name]
            if 'acoustic' in self._detectors:
                self._detectors['acoustic'].config['ast_inference_hz'] = self.rates['ast']
            source = getattr(mission, 'audio_sensor', None)
            if self.enabled['acoustic'] and self._ast_audio is None and source is not None:
                try:
                    acoustic = self._detectors['acoustic']
                    ast_detector = acoustic.detectors.get('ast')
                    if ast_detector is None: raise ValueError('AST detector unavailable')
                    context_ast = ast_detector.config['context_seconds']
                    minimum = acoustic.config['ast_min_context_seconds']
                    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0 for v in (context_ast, minimum)):
                        raise ValueError('Invalid AST context configuration')
                    if context_ast < minimum:
                        raise ValueError('AST context is shorter than the acoustic minimum')
                    self._ast_audio = AudioSensor(source.path, 'ast', window_duration=context_ast, hop_duration=0.5,
                        timeline_offset=source.timeline_offset, provenance=source.provenance, max_age=source.max_age)
                except Exception as exc:
                    self._reader_errors['ast'] = f'{type(exc).__name__}: {exc}'
            if self.enabled['speech'] and self._speech_audio is None and source is not None:
                try:
                    self._speech_audio = AudioSensor(source.path, 'speech', window_duration=context, hop_duration=0.5,
                        timeline_offset=source.timeline_offset, provenance=source.provenance, max_age=source.max_age)
                except Exception as exc:
                    self._reader_errors['speech'] = f'{type(exc).__name__}: {exc}'
            if 'speech' in self._detectors:
                self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='sensefusion-speech')
        except BaseException:
            self.close(); raise

    def _invoke(self, name, function, source, now):
        if not self.enabled[name]: return ComponentResult('disabled')
        if name not in self._detectors: return ComponentResult('error', error=self._load_errors.get(name))
        try:
            value = function(self._detectors[name])
            status = getattr(value, 'status', 'success')
            return ComponentResult(status, source, time.monotonic(), None if source is None else now-source,
                                   value, getattr(value, 'error', None))
        except Exception as exc:
            return ComponentResult('error', source, time.monotonic(), None if source is None else now-source,
                                   error=f'{type(exc).__name__}: {exc}')

    @staticmethod
    def _valid_yam_selection(selection, now):
        """Only throttle inputs whose basic state, samples and timing are valid."""
        if selection.state != 'new' or selection.window is None: return False
        w = selection.window
        try:
            a = w.samples
            return (bool(w.sensor_id) and bool(w.window_id) and w.sample_rate == 16000 and
                    isinstance(a,np.ndarray) and a.dtype == np.float32 and a.ndim == 1 and a.size >= 15600 and
                    np.isfinite(a).all() and not np.any(np.abs(a)>1) and
                    all(math.isfinite(v) for v in (w.start_timestamp,w.end_timestamp,w.timeline_offset,selection.age_seconds)) and
                    selection.age_seconds >= 0 and math.isclose(w.end_timestamp-w.start_timestamp,a.size/16000,abs_tol=1e-6) and
                    math.isclose(now-w.mission_end_timestamp,selection.age_seconds,abs_tol=1e-6))
        except (AttributeError, TypeError, ValueError): return False

    @staticmethod
    def _aggregate_acoustic(yam, ast):
        states = (yam.status, ast.status)
        if states[0] == states[1]: return states[0]
        if all(s in ('skipped','repeated') for s in states): return 'skipped'
        return 'partial'

    def _environment(self, env, now):
        """Recompute each reading's decision-time age without changing the input."""
        adjusted = {}
        owner = getattr(self.mission, 'environment_pipeline', None)
        for name in ('gas','temperature'):
            reading = getattr(env,name,None)
            state = getattr(env,name+'_state','unavailable')
            stamp = getattr(reading,'timestamp_seconds',None)
            age = now-stamp if isinstance(stamp,(int,float)) and not isinstance(stamp,bool) and math.isfinite(stamp) else None
            sensor = getattr(owner, '_gas' if name=='gas' else '_temperature', None)
            maximum = getattr(sensor,'max_age',None)
            if state == 'current' and age is not None and maximum is not None and age>maximum: state='stale'
            adjusted[name] = (reading,state,age,stamp)
        view = SimpleNamespace(video=SimpleNamespace(timestamp_seconds=now),
            gas=adjusted['gas'][0],gas_state=adjusted['gas'][1],gas_age_seconds=adjusted['gas'][2],
            temperature=adjusted['temperature'][0],temperature_state=adjusted['temperature'][1],temperature_age_seconds=adjusted['temperature'][2])
        return view,adjusted

    def peek_decision_seconds(self):
        """Buffer one acquisition group without running perception or health."""
        if self._closed or self._input_eof:
            return None
        if self._next_input is None:
            mission = self.mission.read()
            if mission is None:
                self._input_eof = True
                return None
            video = mission.environment.video
            frame_map = video.frames
            video_pipeline = getattr(getattr(self.mission, 'environment_pipeline', None), 'video_pipeline', None)
            offset = getattr(video_pipeline, 'applied_offset', 0.0)
            times = [video.timestamp_seconds]
            times += [f.timestamp_seconds + (offset if name == 'thermal' else 0) for name,f in frame_map.items() if f is not None]
            now = max(times + ([] if self._last_time is None else [self._last_time]))
            if not math.isfinite(now):
                raise ValueError('Mission decision timestamps must be finite')
            self._next_input = mission, now, offset
        return self._next_input[1]

    def read(self):
        if self._closed: return None
        try:
            if self.peek_decision_seconds() is None:
                self.close(); return None
            mission, now, offset = self._next_input
            self._next_input = None
            self._last_time = now
            video = mission.environment.video
            frame_map = video.frames
            if self.failure_injector is not None:
                mission, self.injection_state = self.failure_injector.apply_mission(mission, now, thermal_offset=offset)
                generation = self.injection_state.audio_generation
                if generation != self._audio_generation:
                    acoustic_detector = self._detectors.get('acoustic')
                    if hasattr(acoustic_detector, 'active'): acoustic_detector.active.clear()
                self._audio_generation = generation
                video = mission.environment.video
                frame_map = video.frames
            results = {}
            for name, key, method in (('person','rgb','infer'),('fire','rgb','infer'),('thermal','thermal','process')):
                frame = frame_map.get(key)
                source = None if frame is None else frame.timestamp_seconds + (offset if key == 'thermal' else 0)
                results[name] = self._invoke(name, lambda d, f=frame, m=method: getattr(d,m)(f), source, now)
                if frame is not None:
                    results[name] = replace(results[name], measurement_id=f'{getattr(frame,"sensor_id",key)}|{getattr(frame,"frame_index","")}|{frame.timestamp_seconds}', content_revision=getattr(frame,'content_revision',''))
            env, readings = self._environment(mission.environment,now)
            results['environment'] = self._invoke('environment', lambda d:d.process(env), None, now)
            for name, (_, state, age, stamp) in readings.items():
                metric_names = ('co_ppm','h2s_ppm','oxygen_percent') if name == 'gas' else ('temperature_c',)
                metrics = getattr(results['environment'].evidence,'metrics',{})
                evidence = {k:metrics[k] for k in metric_names if k in metrics}
                status = state if results['environment'].status == 'success' else results['environment'].status
                if evidence and results['environment'].status == 'success':
                    states = {m.state for m in evidence.values()}
                    status = next(iter(states)) if len(states)==1 else 'partial'
                results['environment_'+name] = ComponentResult(status,stamp,results['environment'].processing_monotonic_seconds,age,evidence,results['environment'].error)
            audio = mission.audio
            try:
                audio_age = None if audio is None else now-audio.mission_end_timestamp
            except (AttributeError,TypeError,ValueError):
                audio_age = None
            maximum = getattr(getattr(self.mission, 'audio_sensor', None), 'max_age', None)
            audio_state = 'stale' if audio_age is not None and maximum is not None and audio_age>maximum else mission.audio_state
            selection = AudioSelection(audio, audio_age, audio_state, mission.audio_is_new)
            if self._valid_yam_selection(selection,now) and self._last_yam is not None and audio.mission_end_timestamp-self._last_yam < 1/self.rates['yamnet']-1e-9:
                selection = None
                yam_skipped = True
            else: yam_skipped = False
            ast_error = self._reader_errors.get('ast')
            try:
                ast = self._ast_audio.read_at(now) if self._ast_audio is not None and ast_error is None else None
                if self.failure_injector is not None:
                    ast = self.failure_injector.apply_audio(ast, now)
            except Exception as exc:
                ast = None; ast_error = f'{type(exc).__name__}: {exc}'
                self._reader_errors['ast'] = ast_error
            acoustic = self._invoke('acoustic', lambda d:d.process(now,selection,ast), None, now)
            if acoustic.status == 'success':
                a = acoustic.evidence
                for name, result in (('yamnet',a.yamnet),('ast',a.ast)):
                    source = result.mission_end_seconds
                    status = 'skipped' if name=='yamnet' and yam_skipped and result.status=='unavailable' else result.status
                    start = getattr(result, 'source_start_seconds', None)
                    source_end = getattr(result, 'source_end_seconds', None)
                    mission_start = start + source - source_end if all(isinstance(x, (int, float)) and math.isfinite(x) for x in (start, source, source_end)) else None
                    results[name] = ComponentResult(status,
                        source,time.monotonic(),None if source is None else now-source,result,result.error,
                        self._audio_generation if self.failure_injector is not None else None, mission_start,
                        getattr(getattr(selection if name == 'yamnet' else ast, 'window', None), 'window_id', None),
                        getattr(getattr(selection if name == 'yamnet' else ast, 'window', None), 'content_revision', None))
                if ast_error is not None: results['ast'] = ComponentResult('error',error=ast_error)
                if results['yamnet'].status == 'success' and selection is not None and selection.window is not None:
                    self._last_yam = selection.window.mission_end_timestamp
                acoustic = ComponentResult(self._aggregate_acoustic(results['yamnet'],results['ast']),
                    processing_monotonic_seconds=acoustic.processing_monotonic_seconds,evidence=acoustic.evidence)
            else:
                results['yamnet'] = results['ast'] = ComponentResult(acoustic.status,error=acoustic.error)
            results['acoustic'] = acoustic
            try: results['speech'] = self._speech(now, acoustic)
            except Exception as exc:
                self._reader_errors['speech'] = f'{type(exc).__name__}: {exc}'
                results['speech'] = ComponentResult('error',error=self._reader_errors['speech'])
            try:
                owner = getattr(self.mission, 'environment_pipeline', None)
                maximums = {name: getattr(getattr(owner, '_' + name, None), 'max_age', None) for name in ('gas', 'temperature')}
                maximums['audio'] = getattr(getattr(self.mission, 'audio_sensor', None), 'max_age', None)
                health = self.health_monitor.assess_mission(mission, now, results, thermal_offset=offset, max_ages=maximums)
            except Exception:
                health = None
            try:
                reliability = self.reliability_scorer.assess(health, now)
            except Exception as exc:
                reliability = ReliabilityReport(now, (), (f'reliability_assessment_error: {type(exc).__name__}: {exc}',))
            epochs = self.injection_state.stream_generations if self.injection_state is not None else ()
            return PerceptionObservation(now, mission, results, health, reliability=reliability, stream_epochs=epochs)
        except BaseException as primary:
            try:
                self.close()
            except (Exception, KeyboardInterrupt) as cleanup:
                if isinstance(cleanup, KeyboardInterrupt) and not isinstance(primary, KeyboardInterrupt):
                    raise
                if cleanup is not primary:
                    primary.add_note(f'Perception cleanup also failed: {cleanup}')
            raise

    def _speech(self, now, acoustic):
        if not self.enabled['speech']: return ComponentResult('disabled')
        if self._executor is None: return ComponentResult('error',error=self._load_errors.get('speech'))
        if 'speech' in self._reader_errors: return ComponentResult('error',error=self._reader_errors['speech'])
        if self._future is not None:
            if self._future_generation != self._audio_generation:
                if self._future.done():
                    try: self._future.result()
                    except Exception: pass
                    self._future = None
                return ComponentResult('superseded', self._future_time, age_seconds=now-self._future_time,
                                       error='microphone failure generation changed', audio_generation=self._future_generation,
                                       source_start_timestamp_seconds=self._future_start, measurement_id=self._future_identity, content_revision=self._future_revision)
            if not self._future.done(): return ComponentResult('pending',self._future_time,age_seconds=now-self._future_time,
                audio_generation=self._future_generation, source_start_timestamp_seconds=self._future_start, measurement_id=self._future_identity, content_revision=self._future_revision)
            future, source = self._future, self._future_time
            self._future = None
            try:
                value, completed = future.result()
                age = now-source
                return ComponentResult('stale' if age>self.speech_max_age else value.status,source,completed,age,value,value.error,
                    self._future_generation, self._future_start, self._future_identity, self._future_revision)
            except Exception as exc:
                return ComponentResult('error',source,time.monotonic(),now-source,error=f'{type(exc).__name__}: {exc}')
        selected = self._speech_audio.read_at(now) if self._speech_audio is not None else None
        if self.failure_injector is not None:
            selected = self.failure_injector.apply_audio(selected, now)
        if selected is None or selected.window is None: return ComponentResult('unavailable')
        if selected.state == 'stale': return ComponentResult('stale',selected.window.mission_end_timestamp,age_seconds=selected.age_seconds)
        hint = acoustic.status in ('success','partial') and acoustic.evidence is not None and any(m.category=='speech' for m in acoustic.evidence.matches)
        self._future_time = selected.window.mission_end_timestamp
        self._future_start = getattr(selected.window, 'mission_start_timestamp', None)
        self._future_generation = self._audio_generation
        self._future_identity = getattr(selected.window, 'window_id', None)
        self._future_revision = getattr(selected.window, 'content_revision', None)
        def transcribe():
            value = self._detectors['speech'].process(now,selected,speech_hint=hint)
            return value, time.monotonic()
        self._future = self._executor.submit(transcribe)
        return ComponentResult('pending',self._future_time,age_seconds=selected.age_seconds,
                               audio_generation=self._future_generation, source_start_timestamp_seconds=self._future_start,
                               measurement_id=self._future_identity, content_revision=self._future_revision)

    def close(self):
        self._next_input = None
        if self._closed:
            if self._close_error is not None:
                raise self._close_error
            return
        self._closed = True
        errors = []
        if self.failure_injector is not None and self._last_time is not None:
            try:
                self.injection_state = self.failure_injector.advance(self._last_time)
                self._audio_generation = self.injection_state.audio_generation
            except (Exception, KeyboardInterrupt) as exc:
                errors.append(exc)
        if self._executor is not None:
            try:
                self._executor.shutdown(wait=True, cancel_futures=False)
            except (Exception, KeyboardInterrupt) as exc:
                errors.append(exc)
            if self._future is not None:
                try:
                    value, completed = self._future.result()
                    source = self._future_time
                    age = self._last_time-source
                    if self._future_generation != self._audio_generation:
                        self.final_speech_result = ComponentResult('superseded', source, completed, age,
                            error='microphone failure generation changed', audio_generation=self._future_generation,
                            source_start_timestamp_seconds=self._future_start, measurement_id=self._future_identity, content_revision=self._future_revision)
                    else:
                        self.final_speech_result = ComponentResult('stale' if age>self.speech_max_age else value.status,
                            source,completed,age,value,value.error,self._future_generation,self._future_start,self._future_identity,self._future_revision)
                except KeyboardInterrupt as exc:
                    errors.append(exc)
                except Exception as exc:
                    self.final_speech_result = ComponentResult('error',self._future_time,error=f'{type(exc).__name__}: {exc}',
                        audio_generation=self._future_generation, source_start_timestamp_seconds=self._future_start,
                        measurement_id=self._future_identity, content_revision=self._future_revision)
                self._future = None
        for resource in (self._ast_audio,self._speech_audio,self.mission):
            if resource is not None:
                try: resource.close()
                except (Exception, KeyboardInterrupt) as exc:
                    errors.append(exc)
        if errors:
            interrupt = next((exc for exc in errors if isinstance(exc, KeyboardInterrupt)), None)
            if interrupt is not None:
                self._close_error = interrupt
                for exc in errors:
                    if exc is not interrupt:
                        interrupt.add_note(f'Additional cleanup failure: {type(exc).__name__}: {exc}')
                raise interrupt
            self._close_error = RuntimeError('Resource cleanup failed: '+ '; '.join(str(e) for e in errors))
            raise self._close_error from errors[0]

    def __enter__(self): return self
    def __exit__(self, *args): self.close()
