"""Bridge simulated measurements to shared perception/fusion contracts.

No rendered frames, neural model calls, truth snapshots, or failure schedules.
Only the delivered sensor status and payload are consumed. Simulation-only
health checks are not diagnoses of physical sensors.
"""
from dataclasses import dataclass, replace
import math
from types import SimpleNamespace

from src.acquisition.numeric_sensor import SensorReading
from src.fusion.engine import FusionEngine
from src.fusion.missing import MissingSensorEngine, MissingSensorObservation
from src.fusion.models import Evidence, EvidencePolarity, FusedObservation
from src.perception.detection import Detection, DetectionResult
from src.perception.environment_detector import EnvironmentDetector
from src.perception.observation import ComponentResult, PerceptionObservation
from src.sensor_health import (Eligibility, HealthAspect, HealthDomain, HealthState,
    ReliabilityScorer, RecoveryMonitor, SensorHealthObservation, SensorHealthReport)
from .sensors import AcousticCue, ThermalCue, SensorDelivery, SensorMeasurement, SensorPoll, NS

MODALITIES = ('rgb', 'thermal', 'audio', 'gas', 'temperature')
PROVENANCE = 'deterministic_simulated_measurement'
DETECTORS = {'sim_rgb_person': 'rgb', 'sim_rgb_fire': 'rgb',
             'sim_thermal': 'thermal', 'sim_acoustic_distress': 'audio',
             'sim_acoustic_fire': 'audio', 'environment_gas': 'gas',
             'environment_temperature': 'temperature'}
TASKS = {'person': ('sim_rgb_person',), 'fire': ('sim_rgb_fire', 'sim_acoustic_fire'),
         'smoke': ('sim_rgb_fire',), 'thermal_hazard': ('sim_thermal',),
         'distress': ('sim_acoustic_distress',), 'explosion_like': (),
         'gas_co': ('environment_gas',), 'gas_h2s': ('environment_gas',),
         'gas_oxygen': ('environment_gas',), 'temperature_hazard': ('environment_temperature',)}
LIMITATIONS = ('Synthetic geometric and scalar sensor proxies; no neural inference, pixels or waveforms',
               'Health uses explicit simulated delivery status and structural checks, not physical fault diagnosis',
               'No target location, spatial coverage or validated hazard extent from perception')


def _number(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _box(value):
    return (isinstance(value, tuple) and len(value) == 4 and all(_number(x) for x in value)
            and 0 <= value[0] < value[2] <= 1 and 0 <= value[1] < value[3] <= 1)


@dataclass(frozen=True)
class ProxyInput:
    """Measurement metadata, never an image frame or an audio waveform."""
    measurement: SensorMeasurement

    @property
    def sensor_id(self): return self.measurement.sensor_id
    @property
    def timestamp_seconds(self): return self.measurement.timestamp_ns / NS
    @property
    def mission_end_timestamp(self): return self.timestamp_seconds
    @property
    def content_revision(self): return self.measurement.content_revision
    @property
    def provenance(self): return {'source': PROVENANCE, 'representation': 'sensor_proxy'}


@dataclass(frozen=True)
class ProxyResult:
    method: str
    payload: object


class SimulatedFusionEngine(FusionEngine):
    detector_modalities = DETECTORS
    task_detectors = TASKS
    thermal_methods = ('simulated_apparent_temperature',)

    def _input(self, obs, modality):
        if modality == 'audio': return obs.mission.audio
        return obs.mission.environment.video.frames.get(modality)

    def _valid_input(self, obs, detector, component):
        modality = DETECTORS.get(detector)
        if modality in ('gas', 'temperature'):
            return super()._valid_input(obs, detector, component)
        item = self._input(obs, modality)
        return (isinstance(item, ProxyInput) and isinstance(component.evidence, ProxyResult)
                and component.evidence.payload is item.measurement.payload
                and component.measurement_id == item.measurement.measurement_id
                and component.content_revision == item.content_revision
                and component.source_timestamp_seconds == item.timestamp_seconds
                and item.timestamp_seconds <= obs.timestamp_seconds)

    def _usability(self, obs, modality):
        if modality not in ('rgb', 'thermal'): return True, ''
        item = self._input(obs, modality)
        if not isinstance(item, ProxyInput): return False, 'simulated_proxy_missing'
        report = obs.health
        if report is None or report.timestamp_seconds != obs.timestamp_seconds:
            return False, 'simulated_proxy_health_missing'
        checks = [r for r in report.observations if r.modality == modality and r.sensor_id == item.sensor_id
                  and r.aspect == HealthAspect.VALIDITY and r.domain == HealthDomain.DATA_QUALITY]
        valid = len(checks) == 1 and checks[0].state == HealthState.HEALTHY
        return valid, '' if valid else 'simulated_proxy_invalid'

    def _extract(self, obs):
        # Shared environmental rules and evidence extraction are unchanged.
        env_components = {k: v for k, v in obs.components.items() if k.startswith('environment_')}
        out = super()._extract(replace(obs, components=env_components))
        out = [replace(e, measurement_id=obs.components[e.detector].measurement_id,
                       content_revision=obs.components[e.detector].content_revision) for e in out]
        for name, component in obs.components.items():
            modality = DETECTORS[name]
            if modality not in ('rgb', 'thermal', 'audio') or component.status != 'success': continue
            if not self._valid_input(obs, name, component): continue
            sample = self._input(obs, modality).measurement
            payload = component.evidence.payload
            if modality == 'rgb':
                cues = [(d.label, d.label, d.confidence, d.bbox_xyxy, d.model_provenance)
                        for d in payload.detections if d.label in
                        (('person',) if name == 'sim_rgb_person' else ('fire', 'smoke'))]
            elif modality == 'thermal':
                cues = [('thermal_hazard', 'simulated_hotspot', None, c.bbox_xyxy,
                         {'apparent_temperature_c': c.apparent_temperature_c}) for c in payload
                        if c.apparent_temperature_c >= 40.0]
            else:
                category = 'distress' if name == 'sim_acoustic_distress' else 'fire_crackle'
                task = 'distress' if category == 'distress' else 'fire'
                cues = [(task, category, c.relative_level, None, {}) for c in payload if c.category == category]
            for index, (task, semantic, score, bbox, detail) in enumerate(cues):
                out.append(Evidence(task, sample.sensor_id, modality, name,
                    sample.timestamp_ns / NS, score, EvidencePolarity.POSITIVE,
                    sample.measurement_id, sample.content_revision, semantic,
                    model_provenance={**detail, 'source': PROVENANCE, 'method': component.evidence.method},
                    sensor_provenance={'source': PROVENANCE},
                    reasons=('simulated_proxy_candidate', 'not_neural_inference'),
                    detection_id=f'{name}:{index}', bbox_xyxy=bbox))
        return out

    def assess(self, obs, extra_evidence=()):
        if extra_evidence: raise ValueError('Simulation adapter accepts only its delivered sensor proxies')
        report = super().assess(obs)
        return replace(report, limitations=(*report.limitations, *LIMITATIONS))


class SimulatedMissingSensorEngine(MissingSensorEngine):
    def __init__(self):
        super().__init__()
        # The simulated microphone emits a distress proxy, not a scream or
        # transcribed phrase. Keep its semantics honest and scope the rule here.
        for rule in self.config['cross_modal_rules']:
            if rule['target'] == 'human_presence':
                rule['semantics'] = ['distress']
                rule['rule_id'] = 'simulated_distress_to_person'

    def _direct_state(self, fused, target, assessment):
        p = fused.perception
        modality = 'rgb' if target == 'human_presence' else 'thermal'
        detector = 'sim_rgb_person' if modality == 'rgb' else 'sim_thermal'
        item = p.mission.environment.video.frames.get(modality)
        if item is None: return 'simulated_sensor_missing', True
        r = self._physical_reliability(p, modality, item.sensor_id, None)
        if r is None or r.eligibility != Eligibility.ELIGIBLE or not r.score:
            return 'simulated_sensor_ineligible', True
        status = p.components[detector].status
        if status in ('success', 'repeated'): return 'simulated_proxy_no_positive', False
        return 'simulated_proxy_' + status, True


class SimulatedPerception:
    """Process each exact due-time SensorPoll once; no sampler or truth access.

    Navigation-only polls advance the input watermark but return None. All
    distinct perception deliveries at a timestamp are processed together.
    """
    def __init__(self, *, max_age_seconds=2.0):
        if not _number(max_age_seconds) or max_age_seconds <= 0:
            raise ValueError('Invalid proxy freshness limit')
        self.max_age = max_age_seconds
        self.environment = EnvironmentDetector()
        self.reliability = ReliabilityScorer.from_file()
        self.recovery = RecoveryMonitor()
        self.fusion = SimulatedFusionEngine()
        self.missing = SimulatedMissingSensorEngine()
        self._last = -1
        self._previous = {}

    def _state(self, d, now):
        m = d.measurement
        if m is None: return 'unavailable', {}
        if d.status == 'frozen' or now - m.timestamp_ns > self.max_age * NS: return 'stale', {}
        if d.status == 'blackout': return 'invalid', {}
        p = m.payload
        if d.modality == 'rgb':
            valid = (isinstance(p, DetectionResult) and p.status == 'success' and all(
                isinstance(det, Detection) and det.label in ('person','fire','smoke') and det.sensor_id == m.sensor_id
                and det.timestamp_seconds == m.timestamp_ns / NS and _box(det.bbox_xyxy)
                and _number(det.confidence) and 0 <= det.confidence <= 1 for det in p.detections))
        elif d.modality == 'thermal':
            valid = isinstance(p, tuple) and all(isinstance(c,ThermalCue) and _box(c.bbox_xyxy)
                   and _number(c.apparent_temperature_c) for c in p)
        elif d.modality == 'audio':
            valid = isinstance(p, tuple) and all(isinstance(c,AcousticCue) and c.category in ('distress','fire_crackle')
                   and _number(c.relative_level) and 0 <= c.relative_level <= 1 for c in p)
        else:
            specs = self.environment.config['metrics']
            keys = ('co_ppm','h2s_ppm','oxygen_percent') if d.modality == 'gas' else ('temperature_c',)
            valid = isinstance(p, SensorReading) and p.sensor_id == m.sensor_id and p.timestamp_seconds == m.timestamp_ns / NS
            if not valid: return 'invalid', {}
            metrics = {k+'_valid': int(_number(p.measurements.get(k)) and specs[k]['minimum'] <= p.measurements[k] <= specs[k]['maximum']) for k in keys}
            return ('current' if all(metrics.values()) else 'invalid'), metrics
        return ('current' if valid else 'invalid'), {}

    def process(self, poll):
        if (not isinstance(poll, SensorPoll) or type(poll.timestamp_ns) is not int or poll.timestamp_ns <= self._last
                or poll.timestamp_ns < 0): raise ValueError('Expected strictly advancing exact sensor poll')
        now = poll.timestamp_ns
        # Backlogged polls could contain intermediate transitions: reject rather
        # than silently process only their final held values.
        if any(d.decision_timestamp_ns != now for d in poll.updates):
            raise ValueError('Consume each due timestamp separately')
        latest = {d.modality: d for d in poll.latest if d.modality in MODALITIES}
        if len(latest) != 5 or sum(d.modality in MODALITIES for d in poll.latest) != 5:
            raise ValueError('All five unique perception deliveries required')
        updates = {d.modality: d for d in poll.updates if d.modality in MODALITIES}
        if len(updates) != sum(d.modality in MODALITIES for d in poll.updates):
            raise ValueError('Duplicate perception update at one timestamp')
        for d in latest.values():
            m = d.measurement
            if (not isinstance(d, SensorDelivery) or d.decision_timestamp_ns != now or
                d.status not in ('current','noise','blackout','frozen','unavailable') or
                (m is None) != (d.status == 'unavailable') or
                (m is not None and (not isinstance(m, SensorMeasurement) or m.modality != d.modality or
                    m.sensor_id != d.sensor_id or type(m.timestamp_ns) is not int or not 0 <= m.timestamp_ns <= now or
                    m.provenance != PROVENANCE or not m.measurement_id or not isinstance(m.content_revision,str)))):
                raise ValueError('Invalid simulated delivery identity or time')
            update = updates.get(d.modality)
            previous = self._previous.get(d.modality)
            if update is not None:
                if (update.measurement is not m or update.sensor_id != d.sensor_id or
                    update.status != d.status or update.is_new != d.is_new or update.restored != d.restored):
                    raise ValueError('Latest delivery does not match its update')
                if d.status in ('current','noise','blackout') and (not d.is_new or m.timestamp_ns != now):
                    raise ValueError('Fresh simulated delivery needs its exact source time')
                if d.status in ('frozen','unavailable') and d.is_new:
                    raise ValueError('A frozen or missing delivery cannot be new')
            elif (previous is None or previous.measurement is not m or previous.status != d.status or
                    previous.sensor_id != d.sensor_id or d.is_new or d.restored):
                raise ValueError('Unannounced change to held simulated delivery')
        self._previous = latest
        self._last = now
        if not any(d.modality in MODALITIES for d in poll.updates): return None
        seconds = now / NS
        states, inputs, components, health = {}, {}, {}, []
        for modality, d in latest.items():
            state, metrics = self._state(d, now)
            states[modality] = state
            m = d.measurement
            stamp = None if m is None else m.timestamp_ns / NS
            age = None if stamp is None else seconds-stamp
            inputs[modality] = None if m is None else (ProxyInput(m) if modality in ('rgb','thermal','audio') else m.payload)
            if modality in ('gas','temperature') and not isinstance(inputs[modality], SensorReading): inputs[modality] = None
            gates = ((HealthAspect.AVAILABILITY, HealthState.UNAVAILABLE if m is None else HealthState.HEALTHY),
                     (HealthAspect.FRESHNESS, HealthState.UNAVAILABLE if m is None else HealthState.STALE if state == 'stale' else HealthState.HEALTHY),
                     (HealthAspect.VALIDITY, HealthState.UNAVAILABLE if m is None else HealthState.INVALID if state == 'invalid' else HealthState.HEALTHY),
                     (HealthAspect.SIGNAL_QUALITY, HealthState.DEGRADED if d.status == 'noise' else HealthState.UNKNOWN),
                     (HealthAspect.TEMPORAL_STABILITY, HealthState.STALE if state == 'stale' else HealthState.UNKNOWN))
            for aspect, value in gates:
                domain = HealthDomain.PHYSICAL_SENSOR if aspect in (HealthAspect.AVAILABILITY,HealthAspect.FRESHNESS) else HealthDomain.DATA_QUALITY
                health.append(SensorHealthObservation(d.sensor_id, modality, domain, aspect, value, seconds, stamp, age,
                    {'source': PROVENANCE}, ('simulated_delivery_and_structure',), metrics if aspect == HealthAspect.VALIDITY else None))
        env = SimpleNamespace(video=SimpleNamespace(timestamp_seconds=seconds, frames={m:inputs[m] for m in ('rgb','thermal')}),
            gas=inputs['gas'], temperature=inputs['temperature'], gas_state=states['gas'], temperature_state=states['temperature'],
            gas_age_seconds=None if inputs['gas'] is None else seconds-inputs['gas'].timestamp_seconds,
            temperature_age_seconds=None if inputs['temperature'] is None else seconds-inputs['temperature'].timestamp_seconds)
        env_result = self.environment.process(env)
        for name, modality in DETECTORS.items():
            d = latest[modality]; m = d.measurement; state = states[modality]
            stamp = None if m is None else m.timestamp_ns / NS
            if modality in ('gas','temperature'):
                keys = ('co_ppm','h2s_ppm','oxygen_percent') if modality == 'gas' else ('temperature_c',)
                payload = {k:env_result.metrics[k] for k in keys}
                status = state
            else:
                method = {'rgb':'geometric_visibility_proxy','thermal':'simulated_apparent_temperature','audio':'simulated_acoustic_level'}[modality]
                payload = ProxyResult(method,m.payload) if state == 'current' else None
                status = ('success' if d.is_new else 'repeated') if state == 'current' else state
            components[name] = ComponentResult(status, stamp, age_seconds=None if stamp is None else seconds-stamp,
                evidence=payload, measurement_id=None if m is None else m.measurement_id,
                content_revision=None if m is None else m.content_revision)
            if not name.startswith('environment_'):
                health.append(SensorHealthObservation(name, modality, HealthDomain.AI_DETECTOR, HealthAspect.EXECUTION,
                    HealthState.HEALTHY if status in ('success','repeated') else HealthState.UNAVAILABLE, seconds,stamp,None if stamp is None else seconds-stamp,
                    {'source':PROVENANCE,'execution':'proxy_conversion_not_AI'}, ('simulated_proxy_execution',)))
        health.append(SensorHealthObservation('environment','environment',HealthDomain.AI_DETECTOR,HealthAspect.EXECUTION,
            HealthState.HEALTHY,seconds,None,None,{'source':PROVENANCE},('demonstration_rule_execution',)))
        report = SensorHealthReport(seconds,tuple(health))
        obs = PerceptionObservation(seconds,SimpleNamespace(environment=env,audio=inputs['audio']),components,report,
            limitations=LIMITATIONS,reliability=self.reliability.assess(report))
        rel, recovery = self.recovery.assess(obs)
        # Recovery's zero weight is not a current usable observation.
        rel = replace(rel, observations=tuple(replace(r,eligibility=Eligibility.INELIGIBLE) if
            r.domain == HealthDomain.PHYSICAL_SENSOR and r.eligibility == Eligibility.ELIGIBLE and r.score == 0 else r for r in rel.observations))
        obs = replace(obs,reliability=rel,recovery=recovery)
        fused = FusedObservation(obs,self.fusion.assess(obs))
        missing = self.missing.assess(fused)
        return MissingSensorObservation(fused,replace(missing,limitations=(*missing.limitations,*LIMITATIONS)))
