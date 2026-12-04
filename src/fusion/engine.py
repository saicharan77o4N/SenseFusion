"""Bounded, causal, task-specific evidence aggregation for perception output."""
from collections import OrderedDict, deque
from dataclasses import dataclass, replace
import json
import math
from pathlib import Path
from collections.abc import Mapping

from src.sensor_health import Eligibility, HealthAspect, HealthDomain, HealthState
from .models import Evidence, EvidencePolarity, EvidenceContribution, FusedAssessment, FusionReport, FusedObservation


@dataclass(frozen=True)
class _ExecutionRecord:
    detector: str
    modality: str
    sensor_id: str
    measurement_id: str
    revision: str
    timestamp: float
    score: float
    method: str = ''
    eligible_metrics: tuple = ()


DETECTOR_TASKS = {'person': {'person'}, 'fire': {'fire','smoke'}, 'thermal': {'thermal_hazard'},
    'yamnet': {'fire','distress','explosion_like'}, 'ast': {'fire','distress','explosion_like'},
    'speech': {'distress'}, 'environment_gas': {'gas_co','gas_h2s','gas_oxygen'},
    'environment_temperature': {'temperature_hazard'}}
DETECTOR_MODALITY = {'person':'rgb','fire':'rgb','thermal':'thermal','yamnet':'audio','ast':'audio',
                     'speech':'audio','environment_gas':'gas','environment_temperature':'temperature'}
TASK_SEMANTICS = {'person': {'person'}, 'fire': {'fire','fire_crackle'}, 'smoke': {'smoke'},
    'thermal_hazard': {'relative_hotspot'}, 'distress': {'cough','scream','phrase_cue'},
    'explosion_like': {'explosion_like'}, 'gas_co': {'co_ppm'}, 'gas_h2s': {'h2s_ppm'},
    'gas_oxygen': {'oxygen_percent'}, 'temperature_hazard': {'temperature_c'}}


class FusionEngine:
    """One instance per replay; never consult failure schedules or injection labels."""
    # Explicit extension points for non-image evidence sources. Recorded
    # defaults and external-evidence admission remain unchanged.
    detector_modalities = DETECTOR_MODALITY
    task_detectors = {
        'person': ('person',), 'fire': ('fire', 'yamnet', 'ast'),
        'smoke': ('fire',), 'thermal_hazard': ('thermal',),
        'distress': ('yamnet', 'ast', 'speech'), 'explosion_like': ('yamnet', 'ast'),
        'gas_co': ('environment_gas',), 'gas_h2s': ('environment_gas',),
        'gas_oxygen': ('environment_gas',), 'temperature_hazard': ('environment_temperature',),
    }
    thermal_methods = ('ordered_lut',)

    def __init__(self, config_path=None):
        path = Path(config_path) if config_path else Path(__file__).resolve().parents[2] / 'config/fusion.json'
        self.config = json.loads(path.read_text(encoding='utf-8'))
        c = self.config
        expected = {'person','fire','smoke','thermal_hazard','distress','explosion_like','gas_co','gas_h2s','gas_oxygen','temperature_hazard'}
        if c.get('schema_version') != 1 or set(c['expected_modalities']) != expected:
            raise ValueError('Invalid fusion configuration')
        if any(type(c[k]) is not int or c[k] < 1 for k in ('cache_capacity','history_capacity')):
            raise ValueError('Invalid fusion capacity')
        for k in ('max_age_seconds','conflict_window_seconds','rgb_black_max_mean','thermal_min_contrast'):
            if isinstance(c[k], bool) or not isinstance(c[k], (int,float)) or not math.isfinite(c[k]) or c[k] < 0:
                raise ValueError('Invalid fusion threshold')
        if c['max_age_seconds'] <= 0: raise ValueError('Maximum age must be positive')
        for modes in c['expected_modalities'].values():
            if not isinstance(modes, list) or not modes or len(set(modes)) != len(modes) or set(modes) - {'rgb','thermal','audio','gas','temperature'}:
                raise ValueError('Invalid expected modalities')
        self.cache = OrderedDict()
        self._executions = {}
        self.execution_cache = OrderedDict()
        self._seen_evidence = OrderedDict()
        self.history = deque(maxlen=c['history_capacity'])
        self._last_time = None
        self._last_revision = {}
        self._last_epochs = {}
        self._last_recovery_generations = {}
        self._epoch_boundaries = {}
        self._last_sensors = {}

    def _clear(self, *, detector=None, modality=None, keep_execution=False):
        for key, ev in list(self.cache.items()):
            if (detector is None or ev.detector == detector) and (modality is None or ev.modality == modality):
                del self.cache[key]
                self._executions.pop(key, None)
        if not keep_execution:
            for name, record in list(self.execution_cache.items()):
                if (detector is None or name == detector) and (modality is None or record.modality == modality):
                    del self.execution_cache[name]

    @staticmethod
    def _key(evidence):
        return (evidence.task, evidence.sensor_id, evidence.detector, evidence.semantic,
                evidence.spatial_scope, evidence.polarity, evidence.detection_id)

    def _put(self, evidence, execution, *, new=True):
        key = self._key(evidence)
        self.cache[key] = evidence
        self._executions[key] = execution
        self.cache.move_to_end(key)
        while len(self.cache) > self.config['cache_capacity']:
            # Deterministic score-based admission prevents ordering of a large
            # detection list from evicting its strongest candidate.
            removed = min(self.cache, key=lambda k: (1.0 if self.cache[k].model_score is None else self.cache[k].model_score, repr(k)))
            del self.cache[removed]
            self._executions.pop(removed, None)
        if new: self.history.append(evidence)

    def _valid_input(self, obs, detector, component):
        """Validate provenance against the component's actual inference input."""
        modality = DETECTOR_MODALITY[detector]
        sensor = self._sensor_id(obs, modality)
        stamp = getattr(component, 'source_timestamp_seconds', None)
        identity = getattr(component, 'measurement_id', None)
        revision = getattr(component, 'content_revision', None)
        if not sensor or not isinstance(stamp, (int, float)) or isinstance(stamp, bool) or not math.isfinite(stamp) or stamp > obs.timestamp_seconds:
            return False
        if modality in ('rgb', 'thermal'):
            frame = obs.mission.environment.video.frames.get(modality)
            if frame is None or getattr(component, 'evidence', None) is None: return False
            expected = f'{frame.sensor_id}|{frame.frame_index}|{frame.timestamp_seconds}'
            health = getattr(obs, 'health', None)
            freshness = [] if health is None else [x for x in health.observations if x.sensor_id == sensor and x.modality == modality and x.aspect == HealthAspect.FRESHNESS and x.domain == HealthDomain.PHYSICAL_SENSOR]
            return (identity == expected and revision == getattr(frame, 'content_revision', '') and len(freshness) == 1 and
                    freshness[0].measurement_timestamp_seconds is not None and
                    math.isclose(stamp, freshness[0].measurement_timestamp_seconds, rel_tol=0, abs_tol=1e-6))
        if modality == 'audio':
            evidence = getattr(component, 'evidence', None)
            if evidence is None: return False
            evidence_id = getattr(evidence, 'window_id', None)
            evidence_end = getattr(evidence, 'mission_end_seconds', None)
            source_start = getattr(evidence, 'source_start_seconds', None)
            source_end = getattr(evidence, 'source_end_seconds', None)
            mission_start = getattr(component, 'source_start_timestamp_seconds', None)
            duration_valid = True
            if source_start is not None and source_end is not None and mission_start is not None:
                duration_valid = (all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in (source_start, source_end, mission_start)) and
                    source_end >= source_start and math.isclose(source_end-source_start, stamp-mission_start, rel_tol=0, abs_tol=1e-6))
            if source_start is None or source_end is None or mission_start is None:
                duration_valid = False
            return (isinstance(identity, str) and bool(identity) and isinstance(revision, str) and
                    evidence_id == identity and
                    ((detector == 'speech' and evidence_end is None) or
                     (isinstance(evidence_end, (int,float)) and not isinstance(evidence_end, bool) and math.isfinite(evidence_end) and math.isclose(stamp, evidence_end, rel_tol=0, abs_tol=1e-6))) and duration_valid)
        reading = getattr(obs.mission.environment, modality, None)
        return (reading is not None and isinstance(getattr(component,'evidence',None), dict) and
                stamp == getattr(reading, 'timestamp_seconds', None))

    def _eligible_execution_metrics(self, obs, modality, sensor, component):
        names = ('co_ppm','h2s_ppm','oxygen_percent') if modality == 'gas' else ('temperature_c',)
        reading = getattr(obs.mission.environment, modality, None)
        values = getattr(reading, 'measurements', {})
        accepted = []
        for name in names:
            reliability = self._reliability(obs, modality, sensor, name if modality == 'gas' else None)
            metric = component.evidence.get(name)
            if (reliability is not None and reliability.eligibility == Eligibility.ELIGIBLE and metric is not None and
                    getattr(metric,'state',None) == 'current' and getattr(metric,'sensor_id',None) == sensor and
                    getattr(metric,'timestamp_seconds',None) == getattr(reading,'timestamp_seconds',None) and
                    getattr(metric,'measurement',None) == values.get(name)):
                accepted.append(name)
        return tuple(accepted)

    @staticmethod
    def _sensor_id(obs, modality):
        mission = getattr(obs, 'mission', None)
        env = getattr(mission, 'environment', None)
        if modality in ('rgb','thermal'):
            item = getattr(getattr(env,'video',None),'frames',{}).get(modality)
        elif modality == 'audio': item = getattr(mission,'audio',None)
        else: item = getattr(env, modality, None)
        return getattr(item, 'sensor_id', None)

    @staticmethod
    def _reliability(obs, modality, sensor_id=None, metric=None):
        report = getattr(obs, 'reliability', None)
        if report is None or report.timestamp_seconds != obs.timestamp_seconds: return None
        matches = [r for r in report.observations if r.domain == HealthDomain.PHYSICAL_SENSOR and r.modality == modality and r.metric == metric and (sensor_id is None or r.sensor_id == sensor_id)]
        return matches[0] if len(matches) == 1 else None

    @staticmethod
    def _execution(obs, detector):
        report = getattr(obs, 'reliability', None)
        if report is None or report.timestamp_seconds != obs.timestamp_seconds: return None
        # Environmental component states are per-metric delivery states; the
        # underlying detector execution status is the shared environment task.
        name = 'environment' if detector in ('environment_gas','environment_temperature') else detector
        matches = [r for r in report.observations if r.domain == HealthDomain.AI_DETECTOR and r.sensor_id == name]
        if len(matches) != 1 or matches[0].eligibility != Eligibility.ELIGIBLE: return None
        return matches[0].score

    def _input_eligible(self, obs, modality, sensor):
        if not sensor: return False
        metrics = ('co_ppm','h2s_ppm','oxygen_percent') if modality == 'gas' else (None,)
        eligible = any((r is not None and r.eligibility == Eligibility.ELIGIBLE) for r in
                       (self._reliability(obs, modality, sensor, metric) for metric in metrics))
        return eligible and self._usability(obs, modality)[0]

    def _usability(self, obs, modality):
        if modality not in ('rgb','thermal'): return True, ''
        health = getattr(obs, 'health', None)
        if health is None or health.timestamp_seconds != obs.timestamp_seconds: return False, 'signal_properties_unavailable'
        items = [x for x in health.observations if x.modality == modality and x.domain == HealthDomain.DATA_QUALITY and x.aspect == HealthAspect.SIGNAL_QUALITY]
        if len(items) != 1 or not items[0].metrics: return False, 'signal_properties_unavailable'
        metric = 'brightness' if modality == 'rgb' else 'contrast'
        value = items[0].metrics.get(metric)
        threshold = self.config['rgb_black_max_mean' if modality == 'rgb' else 'thermal_min_contrast']
        if not isinstance(value, (int,float)) or not math.isfinite(value): return False, 'signal_properties_unavailable'
        if value <= threshold: return False, 'informationless_signal'
        return True, ''

    def _extract(self, obs):
        components = obs.components
        mission = obs.mission
        env = mission.environment
        video = env.video
        out = []
        for detector in ('person','fire'):
            result = components.get(detector)
            frame = video.frames.get('rgb')
            if result is None or result.status != 'success' or frame is None or not self._valid_input(obs, detector, result): continue
            for det in getattr(result.evidence, 'detections', ()):
                label = str(det.label).lower()
                task = 'person' if detector == 'person' and label == 'person' else (label if detector == 'fire' and label in ('fire','smoke') else None)
                bbox = getattr(det, 'bbox_xyxy', None)
                if (task is None or det.sensor_id != frame.sensor_id or det.timestamp_seconds != frame.timestamp_seconds or
                        not isinstance(bbox, (tuple,list)) or len(bbox) != 4 or
                        any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in bbox) or
                        bbox[0] >= bbox[2] or bbox[1] >= bbox[3]):
                    continue
                out.append(Evidence(task, frame.sensor_id, 'rgb', detector, result.source_timestamp_seconds, det.confidence,
                    EvidencePolarity.POSITIVE, result.measurement_id or str(frame.frame_index), result.content_revision or '', label,
                    None, dict(getattr(det,'model_provenance',{}) or {}), dict(getattr(frame,'provenance',{}) or {}), reasons=('model_candidate','video_playback_timing_unverified'),
                    detection_id=f'{det.class_id}:' + ','.join(format(float(v), '.17g') for v in bbox), bbox_xyxy=tuple(bbox)))
        result = components.get('thermal')
        frame = video.frames.get('thermal')
        thermal = getattr(result, 'evidence', None)
        if result is not None and result.status == 'success' and frame is not None and thermal is not None and getattr(thermal,'method',None) == 'ordered_lut' and getattr(thermal,'candidates',()) and self._valid_input(obs, 'thermal', result):
            out.append(Evidence('thermal_hazard', frame.sensor_id, 'thermal', 'thermal', result.source_timestamp_seconds, None,
                EvidencePolarity.POSITIVE, result.measurement_id or str(frame.frame_index), result.content_revision or '', 'relative_hotspot',
                None, {'method':'ordered_lut','palette_provenance':getattr(thermal,'provenance','')}, {}, reasons=('unscored_relative_palette_candidate',)))
        acoustic = components.get('acoustic')
        audio_id = self._sensor_id(obs, 'audio')
        for match in getattr(getattr(acoustic,'evidence',None), 'matches', ()):
            task = {'cough':'distress','scream':'distress','explosion_like':'explosion_like','fire_crackle':'fire'}.get(match.category)
            component = components.get(match.model)
            if (task is None or audio_id is None or component is None or component.status != 'success' or
                    not self._valid_input(obs, match.model, component) or component.measurement_id != match.window_id or
                    component.source_timestamp_seconds != match.mission_window_end_seconds): continue
            out.append(Evidence(task, audio_id, 'audio', match.model, match.mission_window_end_seconds, match.score,
                EvidencePolarity.POSITIVE, component.measurement_id or match.window_id, component.content_revision or '', match.category,
                None, {'model':match.model, 'sha256':match.model_sha256, 'label':match.label}, dict(match.provenance or {}), reasons=('acoustic_candidate',), detection_id=match.label))
        speech = components.get('speech')
        se = getattr(speech,'evidence',None)
        if speech is not None and speech.status == 'success' and getattr(se,'possible_distress',False) and audio_id and self._valid_input(obs, 'speech', speech):
            out.append(Evidence('distress', audio_id, 'audio', 'speech', speech.source_timestamp_seconds, None, EvidencePolarity.POSITIVE,
                speech.measurement_id or getattr(se,'window_id',''), speech.content_revision or '', 'phrase_cue', None,
                {'model':'whisper','sha256':getattr(se,'model_sha256',None)}, dict(getattr(se,'provenance',{}) or {}), reasons=('unscored_phrase_cue',)))
        for name, task, detector in (('co_ppm','gas_co','environment_gas'),('h2s_ppm','gas_h2s','environment_gas'),('oxygen_percent','gas_oxygen','environment_gas'),('temperature_c','temperature_hazard','environment_temperature')):
            component = components.get(detector)
            metric = (getattr(component,'evidence',None) or {}).get(name) if isinstance(getattr(component,'evidence',None),dict) else None
            if metric is None: continue
            stamp = getattr(metric,'timestamp_seconds',None)
            value = getattr(metric,'measurement',None)
            if not isinstance(stamp,(int,float)) or not math.isfinite(stamp) or not isinstance(value,(int,float)) or not math.isfinite(value): continue
            polarity = EvidencePolarity.POSITIVE if getattr(metric,'state',None) == 'current' and getattr(metric,'triggered_rules',()) else EvidencePolarity.UNAVAILABLE
            out.append(Evidence(task, metric.sensor_id, 'gas' if name != 'temperature_c' else 'temperature', detector, stamp, None,
                polarity, f'{metric.sensor_id}|{stamp}', '', name, None, {}, dict(getattr(metric,'provenance',{}) or {}),
                value, getattr(metric,'units',None), ('demonstration_rule_triggered' if polarity == EvidencePolarity.POSITIVE else 'measurement_without_positive_rule',),
                measurement_status=getattr(metric,'state',None), measurement_age_seconds=obs.timestamp_seconds-stamp))
        return out

    def assess(self, obs, extra_evidence=()):
        now = obs.timestamp_seconds
        if isinstance(now,bool) or not isinstance(now,(int,float)) or not math.isfinite(now) or (self._last_time is not None and now < self._last_time):
            raise ValueError('Fusion decision times must be finite and nondecreasing')
        self._last_time = now
        components = obs.components
        prior_executions = dict(self._executions)
        recovery = getattr(obs,'recovery',None)
        for entry in (() if recovery is None else recovery.observations):
            key = (entry.modality,entry.metric)
            previous = self._last_recovery_generations.get(key)
            if previous is not None and previous != entry.generation:
                if entry.modality == 'gas' and entry.metric is not None:
                    for cache_key, ev in list(self.cache.items()):
                        if ev.modality == 'gas' and ev.semantic == entry.metric:
                            del self.cache[cache_key]; self._executions.pop(cache_key,None)
                    record = self.execution_cache.get('environment_gas')
                    if record is not None:
                        self.execution_cache['environment_gas'] = replace(record,eligible_metrics=tuple(x for x in record.eligible_metrics if x != entry.metric))
                elif entry.modality != 'gas':
                    self._clear(modality=entry.modality)
            self._last_recovery_generations[key] = entry.generation
        for modality, epoch in getattr(obs, 'stream_epochs', ()):
            if modality in self._last_epochs and self._last_epochs[modality] != epoch:
                self._clear(modality=modality)
                self._epoch_boundaries[modality] = now
            self._last_epochs[modality] = epoch
        for modality in ('rgb','thermal','audio'):
            sensor = self._sensor_id(obs, modality)
            previous_sensor = self._last_sensors.get(modality)
            if sensor is not None and previous_sensor is not None and sensor != previous_sensor:
                self._clear(modality=modality)
            if sensor is not None: self._last_sensors[modality] = sensor
            reliability = self._reliability(obs, modality, sensor)
            if sensor is None or reliability is None or reliability.eligibility != Eligibility.ELIGIBLE:
                self._clear(modality=modality)
                continue
            usable, _ = self._usability(obs, modality)
            if not usable:
                self._clear(modality=modality)
                continue
            item = (obs.mission.audio if modality == 'audio' else obs.mission.environment.video.frames.get(modality))
            revision = getattr(item,'content_revision','')
            previous = self._last_revision.get(modality)
            if previous is not None and revision != previous: self._clear(modality=modality)
            self._last_revision[modality] = revision
        for detector in self.detector_modalities:
            component = components.get(detector)
            status = getattr(component,'status','unavailable')
            if status not in ('success','current','partial','no_speech','skipped','repeated','pending'):
                self._clear(detector=detector)
            elif status in ('success','current', 'partial', 'no_speech'):
                self._clear(detector=detector, keep_execution=True)
                score = self._execution(obs, detector)
                modality = self.detector_modalities[detector]
                sensor = self._sensor_id(obs, modality)
                if score is not None and self._valid_input(obs, detector, component) and self._input_eligible(obs, modality, sensor):
                    stamp = component.source_timestamp_seconds
                    identity = getattr(component,'measurement_id',None) or f'{sensor}|{stamp}'
                    revision = getattr(component,'content_revision',None) or ''
                    eligible_metrics = self._eligible_execution_metrics(obs,modality,sensor,component) if modality in ('gas','temperature') else ()
                    if ((modality not in ('gas','temperature') or eligible_metrics) and
                            stamp > self._epoch_boundaries.get(modality, -math.inf) and now - stamp < self.config['max_age_seconds']):
                        self.execution_cache[detector] = _ExecutionRecord(detector,modality,sensor,identity,revision,stamp,score,
                            getattr(getattr(component,'evidence',None),'method',''),eligible_metrics)
                        self.execution_cache.move_to_end(detector)
                    else:
                        self.execution_cache.pop(detector, None)
                else:
                    self.execution_cache.pop(detector, None)
            else:
                revision = getattr(component,'content_revision',None)
                record = self.execution_cache.get(detector)
                if record is not None and revision is not None and revision != record.revision:
                    self.execution_cache.pop(detector, None)
                for key, ev in list(self.cache.items()):
                    if ev.detector == detector and revision is not None and revision != ev.content_revision:
                        del self.cache[key]
                        self._executions.pop(key, None)
        while len(self.execution_cache) > self.config['cache_capacity']: self.execution_cache.popitem(last=False)
        for detector, record in list(self.execution_cache.items()):
            if (now-record.timestamp >= self.config['max_age_seconds'] or self._sensor_id(obs, record.modality) != record.sensor_id):
                del self.execution_cache[detector]
        fresh = self._extract(obs)
        for ev in extra_evidence:
            component = components.get(getattr(ev, 'detector', None))
            if (isinstance(ev, Evidence) and isinstance(ev.detector, str) and ev.detector in DETECTOR_TASKS and
                    isinstance(ev.task, str) and ev.task in DETECTOR_TASKS[ev.detector] and
                    ev.modality == DETECTOR_MODALITY[ev.detector] and isinstance(ev.polarity, EvidencePolarity) and
                    isinstance(ev.sensor_id, str) and ev.sensor_id == self._sensor_id(obs, ev.modality) and
                    isinstance(ev.measurement_id, str) and bool(ev.measurement_id) and
                    isinstance(ev.detection_id, str) and
                    isinstance(ev.content_revision, str) and isinstance(ev.semantic, str) and ev.semantic in TASK_SEMANTICS[ev.task] and
                    (ev.spatial_scope is None or isinstance(ev.spatial_scope, str) and bool(ev.spatial_scope)) and
                    (ev.bbox_xyxy is None or bool(ev.detection_id) and isinstance(ev.bbox_xyxy, tuple) and len(ev.bbox_xyxy) == 4 and
                     all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in ev.bbox_xyxy) and
                     ev.bbox_xyxy[0] < ev.bbox_xyxy[2] and ev.bbox_xyxy[1] < ev.bbox_xyxy[3]) and
                    isinstance(ev.model_provenance, Mapping) and bool(ev.model_provenance) and isinstance(ev.sensor_provenance, Mapping) and
                    component is not None and getattr(component,'status',None) == 'success' and
                    (ev.detector != 'thermal' or getattr(getattr(component,'evidence',None),'method',None) == 'ordered_lut') and
                    self._valid_input(obs, ev.detector, component) and ev.measurement_id == component.measurement_id and
                    ev.content_revision == (component.content_revision or '') and
                    ev.source_timestamp_seconds == component.source_timestamp_seconds):
                fresh.append(ev)
        # Collapse duplicate identical identities within a result, keeping the
        # strongest score regardless of detector output order.
        candidates = {}
        for ev in fresh:
            if not isinstance(ev, Evidence) or ev.origin != 'observed': continue
            key = (self._key(ev), ev.measurement_id, ev.content_revision)
            old = candidates.get(key)
            if old is None or (ev.model_score if ev.model_score is not None else -1) > (old.model_score if old.model_score is not None else -1):
                candidates[key] = ev
        fresh = list(candidates.values())
        accepted = set()
        for ev in fresh:
            if not isinstance(ev,Evidence) or ev.origin != 'observed' or ev.task not in self.config['expected_modalities'] or ev.modality not in self.config['expected_modalities'][ev.task]: continue
            if isinstance(ev.source_timestamp_seconds,bool) or not isinstance(ev.source_timestamp_seconds,(int,float)) or not math.isfinite(ev.source_timestamp_seconds) or ev.source_timestamp_seconds > now: continue
            if now - ev.source_timestamp_seconds >= self.config['max_age_seconds']: continue
            if ev.source_timestamp_seconds <= self._epoch_boundaries.get(ev.modality, -math.inf): continue
            if ev.model_score is not None and (isinstance(ev.model_score,bool) or not isinstance(ev.model_score,(int,float)) or not math.isfinite(ev.model_score) or not 0 <= ev.model_score <= 1): continue
            if not ev.sensor_id or not ev.measurement_id: continue
            # Never admit visual/audio predictions captured while their current
            # stream is missing, ineligible or informationless. Otherwise they
            # could become eligible later after a quality recovery.
            if ev.modality in ('rgb','thermal','audio'):
                rel = self._reliability(obs, ev.modality, ev.sensor_id)
                usable, _ = self._usability(obs, ev.modality)
                if (self._sensor_id(obs, ev.modality) != ev.sensor_id or rel is None or
                        rel.eligibility != Eligibility.ELIGIBLE or not usable):
                    continue
            key = self._key(ev)
            seen_key = (key, ev.measurement_id, ev.content_revision)
            old = self._seen_evidence.get(seen_key)
            new = old is None
            if new:
                self._seen_evidence[seen_key] = ev
                while len(self._seen_evidence) > self.config['history_capacity']: self._seen_evidence.popitem(last=False)
            execution = self._execution(obs, ev.detector)
            if not new and getattr(components.get(ev.detector), 'status', None) in ('skipped','repeated','pending'):
                execution = prior_executions.get(key)
            self._put(ev if new else old, execution, new=new)
            if new: accepted.add(key)
        for key, ev in list(self.cache.items()):
            if now-ev.source_timestamp_seconds > self.config['max_age_seconds']:
                del self.cache[key]
                self._executions.pop(key, None)
        assessments = []
        for task, modalities in self.config['expected_modalities'].items():
            contributions = []
            measurements = []
            for key, ev in self.cache.items():
                if ev.task != task: continue
                age = now-ev.source_timestamp_seconds
                freshness = max(0., 1. - age/self.config['max_age_seconds'])
                metric = ev.semantic if ev.modality == 'gas' else None
                r = self._reliability(obs, ev.modality, ev.sensor_id, metric)
                component = components.get(ev.detector)
                status = getattr(component,'status','unavailable')
                is_cached = key not in accepted
                per_metric_current = (status == 'partial' and ev.detector == 'environment_gas' and
                    getattr((getattr(component,'evidence',None) or {}).get(ev.semantic), 'state', None) == 'current')
                execution = self._executions.get(key) if status in ('success','current') or per_metric_current or (is_cached and status in ('skipped','repeated','pending')) else None
                usable, reason = self._usability(obs, ev.modality)
                current_metric = None
                if ev.measurement is not None and isinstance(getattr(component,'evidence',None), dict):
                    current_metric = component.evidence.get(ev.semantic)
                reading = getattr(obs.mission.environment, ev.modality, None) if ev.measurement is not None else None
                metric_current = (ev.measurement is None or (ev.measurement_status == 'current' and current_metric is not None and
                    getattr(current_metric,'state',None) == 'current' and getattr(current_metric,'sensor_id',None) == ev.sensor_id and
                    getattr(current_metric,'timestamp_seconds',None) == ev.source_timestamp_seconds and
                    self._sensor_id(obs, ev.modality) == ev.sensor_id and
                    getattr(obs.mission.environment, ev.modality + '_state',None) == 'current' and
                    getattr(reading,'timestamp_seconds',None) == ev.source_timestamp_seconds and
                    getattr(reading,'measurements',{}).get(ev.semantic) == ev.measurement))
                valid = r is not None and r.eligibility == Eligibility.ELIGIBLE and r.score is not None and usable and execution is not None and freshness > 0 and metric_current
                weight = (r.score * execution * freshness * (1. if ev.model_score is None else ev.model_score)) if valid else 0.
                reasons = list(ev.reasons) + ([] if usable else [reason])
                if not valid: reasons.append('current_evidence_ineligible')
                if is_cached: reasons.append('cached_not_new')
                contributions.append(EvidenceContribution(ev,age,freshness,None if r is None else r.score,execution,status,valid,is_cached,weight,tuple(reasons)))
                if ev.measurement is not None and valid:
                    measurements.append(replace(ev, measurement_age_seconds=age))
            positive = [c for c in contributions if c.eligible and c.evidence.polarity is EvidencePolarity.POSITIVE]
            negative = [c for c in contributions if c.eligible and c.evidence.polarity is EvidencePolarity.NEGATIVE]
            modality_weights = [max((c.weight for c in positive if c.evidence.modality == m), default=0.) for m in modalities]
            support = sum(modality_weights)/len(modalities) if positive else (0. if negative else None)
            covered = 0
            coverage_reasons = []
            unknown_factors = False
            for modality in modalities:
                sensor = self._sensor_id(obs, modality)
                metric = {'gas_co':'co_ppm','gas_h2s':'h2s_ppm','gas_oxygen':'oxygen_percent'}.get(task) if modality == 'gas' else None
                rel = self._reliability(obs, modality, sensor, metric) if sensor else None
                if rel is None or any(f.state == HealthState.UNKNOWN for f in rel.factors): unknown_factors = True
                usable, unusable_reason = self._usability(obs, modality)
                names = self.task_detectors[task]
                modality_names = [n for n in names if self.detector_modalities[n] == modality]
                records = [self.execution_cache[n] for n in modality_names if n in self.execution_cache and self.execution_cache[n].sensor_id == sensor and
                           (metric is None or metric in self.execution_cache[n].eligible_metrics)]
                executions = [record.score * max(0., 1. - (now-record.timestamp)/self.config['max_age_seconds']) for record in records]
                unverified_thermal = task == 'thermal_hazard' and not any(r.method in self.thermal_methods for r in records)
                if unverified_thermal:
                    executions = []
                if rel is not None and rel.eligibility == Eligibility.ELIGIBLE and rel.score is not None and usable and executions:
                    covered += rel.score * max(executions)
                    coverage_reasons.append(modality + ':eligible_coverage')
                elif sensor is None:
                    coverage_reasons.append(modality + ':measurement_unavailable')
                elif rel is None:
                    coverage_reasons.append(modality + ':reliability_unknown')
                elif rel.eligibility != Eligibility.ELIGIBLE:
                    coverage_reasons.append(modality + ':reliability_' + rel.eligibility.value)
                elif not usable:
                    coverage_reasons.append(modality + ':' + unusable_reason)
                elif unverified_thermal:
                    coverage_reasons.append(modality + ':palette_unverified')
                else:
                    coverage_reasons.append(modality + ':execution_unavailable')
            coverage = covered/len(modalities)
            conflicts = []
            for p in positive:
                for n in negative:
                    a,b = p.evidence,n.evidence
                    if a.semantic == b.semantic and a.spatial_scope and a.spatial_scope == b.spatial_scope and a.sensor_id == b.sensor_id and abs(a.source_timestamp_seconds-b.source_timestamp_seconds) <= self.config['conflict_window_seconds']:
                        conflicts.append('comparable_positive_negative_conflict')
            uncertainty = tuple(x for x, condition in (('uncalibrated_support',True),('unknown_health_factors',unknown_factors),('comparable_evidence_conflict',bool(conflicts)),('incomplete_coverage',coverage < 1),('no_positive_evidence',not positive),('no_verified_cross_modal_registration',len(modalities)>1)) if condition)
            current_ids = {(m.sensor_id,m.measurement_id,m.semantic) for m in measurements}
            historical = tuple(replace(e, measurement_age_seconds=now-e.source_timestamp_seconds,
                measurement_status=e.measurement_status if e.measurement_status != 'current' else 'historical') for e in self.history
                if e.task == task and e.measurement is not None and (e.sensor_id,e.measurement_id,e.semantic) not in current_ids)
            assessments.append(FusedAssessment(task,support,coverage,uncertainty,tuple(sorted(set(conflicts))),tuple(contributions),tuple(measurements),('fixed_modality_denominator','empty_detections_are_not_negative',*coverage_reasons),historical))
        return FusionReport(now,tuple(assessments))


class FusionPipeline:
    """Optional wrapper around an owned PerceptionPipeline."""
    def __init__(self, perception, engine=None):
        self.perception = perception
        self.engine = engine or FusionEngine()
    def read(self):
        item = self.perception.read()
        return None if item is None else FusedObservation(item, self.engine.assess(item))
    def close(self): self.perception.close()
    def __enter__(self): return self
    def __exit__(self, *args): self.close()
