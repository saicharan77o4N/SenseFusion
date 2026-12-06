"""Causal, explicitly non-operational missing-sensor inference and estimates."""
from collections import deque
from dataclasses import dataclass, replace
from enum import Enum
import json
import math
from pathlib import Path

from src.sensor_health import Eligibility, HealthAspect, HealthDomain, HealthState
from .models import Evidence, EvidencePolarity, FusedObservation


class InformationKind(str, Enum):
    OBSERVED = 'observed'
    INFERRED = 'inferred'
    UNKNOWN = 'unknown'


@dataclass(frozen=True)
class InferenceObservation:
    target: str
    kind: InformationKind
    timestamp_seconds: float
    support: float | None
    rule_id: str | None
    sources: tuple
    assumptions: tuple
    uncertainty: tuple


@dataclass(frozen=True)
class ReconstructionSource:
    sensor_id: str
    timestamp_seconds: float
    value: float
    provenance: dict
    reliability: float


@dataclass(frozen=True)
class ReconstructionObservation:
    metric: str
    kind: InformationKind
    timestamp_seconds: float
    value: float | None
    units: str
    method: str | None
    source_timestamps: tuple
    sensor_id: str | None
    provenance: dict
    uncertainty_range: tuple | None
    reasons: tuple
    confidence_weight: float | None = None
    sources: tuple = ()


@dataclass(frozen=True)
class MissingSensorReport:
    timestamp_seconds: float
    inferences: tuple
    reconstructions: tuple
    limitations: tuple = ('Heuristic support and ranges are not calibrated probabilities or prediction intervals',
                         'Inferred quantities are not observations or safety assessments')


@dataclass(frozen=True)
class MissingSensorObservation:
    fused: FusedObservation
    missing: MissingSensorReport


class MissingSensorEngine:
    """Consumes direct fusion reports only; predictions never enter history."""
    thermal_methods = ('ordered_lut',)
    METRICS = {'co_ppm':('gas_co','gas','ppm'), 'h2s_ppm':('gas_h2s','gas','ppm'),
               'oxygen_percent':('gas_oxygen','gas','%'), 'temperature_c':('temperature_hazard','temperature','°C')}

    def __init__(self, config_path=None, *, method=None):
        path = Path(config_path) if config_path else Path(__file__).resolve().parents[2]/'config/missing_sensor.json'
        self.config = json.loads(path.read_text(encoding='utf-8'))
        c = self.config
        if c.get('schema_version') != 1 or type(c['history_capacity']) is not int or type(c['minimum_samples']) is not int or not 3 <= c['minimum_samples'] <= c['history_capacity']:
            raise ValueError('Invalid missing-sensor history configuration')
        for key in ('max_horizon_seconds','max_history_age_seconds','max_inter_sample_gap_seconds','cross_modal_max_age_seconds','rule_strength'):
            value = c[key]
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value < 0:
                raise ValueError('Invalid missing-sensor threshold')
        if any(c[k] <= 0 for k in ('max_horizon_seconds','max_history_age_seconds','max_inter_sample_gap_seconds','cross_modal_max_age_seconds')) or c['rule_strength'] > 1:
            raise ValueError('Invalid inference horizon or strength')
        uncertainty = c['uncertainty_by_metric']
        if not isinstance(uncertainty, dict) or set(uncertainty) != set(self.METRICS):
            raise ValueError('Invalid metric uncertainty configuration')
        for settings in uncertainty.values():
            if not isinstance(settings, dict) or set(settings) != {'floor','growth_per_second'} or any(
                isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or v < 0 for v in settings.values()):
                raise ValueError('Invalid metric uncertainty parameters')
        if set(c['ranges']) != set(self.METRICS): raise ValueError('Invalid measurement ranges')
        for bounds in c['ranges'].values():
            if not isinstance(bounds, list) or len(bounds) != 2 or any(isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(x) for x in bounds) or bounds[0] >= bounds[1]:
                raise ValueError('Invalid measurement range')
        allowed = {'human_presence': ('person','distress',{'scream','phrase_cue'},True),
                   'combustion_activity': ('fire','fire',{'fire_crackle'},False),
                   'thermal_hazard': ('thermal_hazard','fire',{'fire'},True),
                   'combustion_environment': (None,'smoke',{'smoke'},False)}
        rules = c['cross_modal_rules']
        if not isinstance(rules,list): raise ValueError('Invalid cross-modal rules')
        seen_targets, seen_ids = set(), set()
        for rule in rules:
            if not isinstance(rule,dict) or set(rule) != {'target','observed_task','source_task','semantics','rule_id','only_when_unavailable'}:
                raise ValueError('Invalid cross-modal rule')
            target = rule['target']
            if not isinstance(target,str) or target not in allowed or target in seen_targets or not isinstance(rule['rule_id'],str) or not rule['rule_id'] or rule['rule_id'] in seen_ids:
                raise ValueError('Invalid cross-modal target or rule ID')
            observed, source, semantics, requires_missing = allowed[target]
            if (rule['observed_task'] != observed or rule['source_task'] != source or
                    not isinstance(rule['semantics'],list) or not rule['semantics'] or
                    any(not isinstance(s,str) or s not in semantics for s in rule['semantics']) or
                    len(set(rule['semantics'])) != len(rule['semantics']) or
                    type(rule['only_when_unavailable']) is not bool or
                    (requires_missing and not rule['only_when_unavailable'])):
                raise ValueError('Unsafe cross-modal mapping')
            seen_targets.add(target); seen_ids.add(rule['rule_id'])
        self.method = method or c['method']
        if self.method not in ('persistence','trend'): raise ValueError('Invalid reconstruction method')
        self._history = {m:deque(maxlen=c['history_capacity']) for m in self.METRICS}
        self._sensor = {}
        self._last_time = None

    @staticmethod
    def _physical_reliability(perception, modality, sensor_id, metric):
        report = perception.reliability
        if report is None or report.timestamp_seconds != perception.timestamp_seconds: return None
        records = [r for r in report.observations if r.domain == HealthDomain.PHYSICAL_SENSOR and r.modality == modality and r.sensor_id == sensor_id and r.metric == (metric if modality == 'gas' else None)]
        return records[0] if len(records) == 1 else None

    def _observe(self, fused, metric, assessment, now, *, store=True):
        perception = fused.perception
        modality = self.METRICS[metric][1]
        env = perception.mission.environment
        reading = getattr(env,modality,None)
        if reading is None: return None
        sensor = getattr(reading,'sensor_id',None)
        if sensor and self._sensor.get(metric) not in (None,sensor):
            self._history[metric].clear()
            self._sensor[metric] = sensor
        if getattr(env,modality+'_state',None) != 'current': return None
        r = self._physical_reliability(perception,modality,sensor,metric)
        if r is None or r.eligibility != Eligibility.ELIGIBLE or r.score is None: return None
        for ev in assessment.measurements:
            if not isinstance(ev,Evidence) or ev.origin != 'observed' or ev.semantic != metric or ev.measurement_status != 'current' or ev.sensor_id != sensor: continue
            stamp, value = ev.source_timestamp_seconds, ev.measurement
            if (isinstance(stamp,bool) or not isinstance(stamp,(int,float)) or not math.isfinite(stamp) or stamp > now or
                    isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or
                    not self.config['ranges'][metric][0] <= value <= self.config['ranges'][metric][1] or
                    getattr(reading,'timestamp_seconds',None) != stamp or getattr(reading,'measurements',{}).get(metric) != value): continue
            self._sensor[metric] = sensor
            history = self._history[metric]
            if history and (stamp < history[-1][0] or (stamp == history[-1][0] and value != history[-1][1])):
                return None
            if not store or now-stamp > self.config['max_history_age_seconds']:
                return ev
            if history and stamp > history[-1][0] and stamp-history[-1][0] > self.config['max_inter_sample_gap_seconds']:
                history.clear()
            if not history or stamp > history[-1][0]: history.append((stamp,float(value),dict(ev.sensor_provenance or {}),float(r.score)))
            return ev
        return None

    def _estimate(self, metric, now):
        history = self._history[metric]
        sources = tuple(ReconstructionSource(self._sensor[metric], t, value, dict(provenance), reliability)
                        for t,value,provenance,reliability in history)
        if len(history) < self.config['minimum_samples']:
            return ReconstructionObservation(metric,InformationKind.UNKNOWN,now,None,self.METRICS[metric][2],None,tuple(x[0] for x in history),self._sensor.get(metric),{},None,('insufficient_distinct_observations',), sources=sources)
        last_t, last_v, provenance, reliability = history[-1]
        horizon = now-last_t
        if horizon < 0 or horizon > self.config['max_horizon_seconds']:
            return ReconstructionObservation(metric,InformationKind.UNKNOWN,now,None,self.METRICS[metric][2],None,tuple(x[0] for x in history),self._sensor.get(metric),provenance,None,('prediction_horizon_expired',), sources=sources)
        value = last_v
        if self.method == 'trend':
            t0,v0,_,_ = history[-2]
            value += (last_v-v0)/(last_t-t0)*horizon
        low, high = self.config['ranges'][metric]
        if not math.isfinite(value) or not low <= value <= high:
            return ReconstructionObservation(metric,InformationKind.UNKNOWN,now,None,self.METRICS[metric][2],self.method,tuple(x[0] for x in history),self._sensor.get(metric),provenance,None,('prediction_outside_plausible_range',), sources=sources)
        # One-step causal residuals from past observations, not holdout/future data.
        residuals = []
        for i in range(1,len(history)):
            prediction = history[i-1][1]
            if self.method == 'trend' and i >= 2:
                a,b = history[i-2],history[i-1]
                prediction += (b[1]-a[1])/(b[0]-a[0])*(history[i][0]-b[0])
            residuals.append(abs(history[i][1]-prediction))
        error = sum(residuals)/len(residuals)
        settings = self.config['uncertainty_by_metric'][metric]
        width = settings['floor']+error+settings['growth_per_second']*horizon
        return ReconstructionObservation(metric,InformationKind.INFERRED,now,value,self.METRICS[metric][2],self.method,
            tuple(x[0] for x in history),self._sensor[metric],provenance,(max(low,value-width),min(high,value+width)),
            ('heuristic_range_not_calibrated','based_only_on_prior_valid_measurements',f'age_seconds={horizon:g}',f'historical_mae={error:g}'),
            reliability / (1+horizon/self.config['max_horizon_seconds']), sources)

    def _direct_state(self, fused, target, assessment):
        """Return explicit target condition and whether an inference is allowed."""
        modality = 'rgb' if target == 'human_presence' else 'thermal'
        detector = 'person' if modality == 'rgb' else 'thermal'
        perception = fused.perception
        frame = getattr(perception.mission.environment.video, 'frames', {}).get(modality)
        if frame is None:
            return 'sensor_missing', True
        health = getattr(perception, 'health', None)
        if health is None or health.timestamp_seconds != perception.timestamp_seconds:
            return 'sensor_health_unknown', True
        items = [x for x in health.observations if x.modality == modality and x.sensor_id == getattr(frame,'sensor_id',None)
                 and ((x.domain == HealthDomain.PHYSICAL_SENSOR and x.aspect in (HealthAspect.AVAILABILITY, HealthAspect.FRESHNESS)) or
                      (x.domain == HealthDomain.DATA_QUALITY and x.aspect == HealthAspect.VALIDITY))]
        states = {x.aspect:x.state for x in items}
        for state, label in ((HealthState.UNAVAILABLE,'sensor_unavailable'),(HealthState.STALE,'sensor_stale'),
                             (HealthState.INVALID,'sensor_invalid'),(HealthState.FAILED,'sensor_failed')):
            if state in states.values(): return label, True
        if any(states.get(a) not in (HealthState.HEALTHY,HealthState.RECOVERING) for a in
               (HealthAspect.AVAILABILITY,HealthAspect.FRESHNESS,HealthAspect.VALIDITY)):
            return 'sensor_health_unknown', True
        reliability = self._physical_reliability(perception,modality,getattr(frame,'sensor_id',None),None)
        if reliability is None or reliability.eligibility == Eligibility.UNKNOWN:
            return 'sensor_reliability_unknown', True
        if reliability.eligibility != Eligibility.ELIGIBLE:
            return 'sensor_ineligible', True
        signal = [x for x in health.observations if x.modality == modality and x.sensor_id == frame.sensor_id and
                  x.domain == HealthDomain.DATA_QUALITY and x.aspect == HealthAspect.SIGNAL_QUALITY]
        metric = 'brightness' if modality == 'rgb' else 'contrast'
        measured = signal[0].metrics.get(metric) if len(signal) == 1 and signal[0].metrics else None
        if not isinstance(measured,(int,float)) or isinstance(measured,bool) or not math.isfinite(measured):
            return 'sensor_quality_unknown', True
        if measured <= 0 or modality + ':informationless_signal' in assessment.reasons:
            return 'sensor_informationless', True
        component = perception.components.get(detector)
        status = getattr(component,'status','unavailable')
        if status in ('skipped','repeated','pending'):
            return 'direct_inference_' + status, False
        if status not in ('success',):
            return 'direct_execution_' + status, True
        if getattr(component,'evidence',None) is None:
            return 'direct_result_unknown', True
        if modality == 'thermal' and getattr(getattr(component,'evidence',None),'method',None) not in self.thermal_methods:
            return 'direct_palette_unverified', True
        return 'direct_success_no_positive', False

    def assess(self, fused):
        if not isinstance(fused,FusedObservation): raise TypeError('Expected direct FusedObservation, not an inferred report')
        now = fused.perception.timestamp_seconds
        if fused.fusion.timestamp_seconds != now or not isinstance(now,(int,float)) or isinstance(now,bool) or not math.isfinite(now) or (self._last_time is not None and now < self._last_time):
            raise ValueError('Mismatched or noncausal decision timestamp')
        self._last_time = now
        assessments = {a.task:a for a in fused.fusion.assessments}
        reconstructions = []
        for metric,(task,_,units) in self.METRICS.items():
            history = self._history[metric]
            while history and now-history[0][0] > self.config['max_history_age_seconds']:
                history.popleft()
            conflicts = assessments[task].disagreement
            if conflicts:
                # The disagreement does not identify which contributing values
                # remain trustworthy, so do not reuse prior samples afterward.
                history.clear()
            ev = self._observe(fused,metric,assessments[task],now,store=not bool(conflicts))
            if ev is not None:
                rel = self._physical_reliability(fused.perception,self.METRICS[metric][1],ev.sensor_id,metric).score
                source = ReconstructionSource(ev.sensor_id,ev.source_timestamp_seconds,ev.measurement,dict(ev.sensor_provenance or {}),rel)
                reasons = ('direct_eligible_measurement',) + (('direct_evidence_conflict',*conflicts) if conflicts else ())
                reconstructions.append(ReconstructionObservation(metric,InformationKind.OBSERVED,now,ev.measurement,units,None,(ev.source_timestamp_seconds,),ev.sensor_id,dict(ev.sensor_provenance or {}),None,reasons,rel,(source,)))
            else:
                estimate = self._estimate(metric,now)
                if conflicts:
                    estimate = replace(estimate,kind=InformationKind.UNKNOWN,value=None,method=None,uncertainty_range=None,
                                       confidence_weight=None,reasons=(*estimate.reasons,'source_evidence_conflict',*conflicts))
                reconstructions.append(estimate)
        inferences = []
        for mapping in self.config['cross_modal_rules']:
            target, observed_task, source_task = mapping['target'], mapping['observed_task'], mapping['source_task']
            semantics, rule, only_missing = mapping['semantics'], mapping['rule_id'], mapping['only_when_unavailable']
            target_assessment = assessments.get(observed_task) if observed_task else None
            observed = [] if target_assessment is None else [c for c in target_assessment.contributions if c.eligible and c.evidence.origin == 'observed' and c.evidence.polarity is EvidencePolarity.POSITIVE and (target != 'combustion_activity' or c.evidence.semantic == 'fire')]
            if observed:
                uncertainty = tuple(dict.fromkeys((*target_assessment.uncertainty, *target_assessment.disagreement,
                                                   *(('direct_evidence_conflict',) if target_assessment.disagreement else ()))))
                inferences.append(InferenceObservation(target,InformationKind.OBSERVED,now,target_assessment.support,None,tuple(c.evidence for c in observed),('direct_candidate_not_confirmation',),uncertainty))
                continue
            source = assessments[source_task]
            direct_state, unavailable = self._direct_state(fused,target,target_assessment) if only_missing else ('not_required',True)
            candidates = [c for c in source.contributions if c.eligible and c.weight > 0 and c.evidence.origin == 'observed' and c.evidence.polarity is EvidencePolarity.POSITIVE and c.evidence.semantic in semantics and c.age_seconds < self.config['cross_modal_max_age_seconds']]
            if target_assessment is not None and target_assessment.disagreement:
                candidates = []
                reason = 'target_evidence_conflict'
            elif source.disagreement:
                candidates = []
                reason = 'source_evidence_conflict'
            elif only_missing and not unavailable:
                candidates = []
                reason = 'target_not_unavailable'
            else: reason = 'insufficient_eligible_source_evidence'
            # Multiple consumers of the same physical input do not multiply support.
            if candidates:
                best = max(candidates,key=lambda c:c.weight * max(0.,1-c.age_seconds/self.config['cross_modal_max_age_seconds']))
                support = self.config['rule_strength'] * best.weight * max(0.,1-best.age_seconds/self.config['cross_modal_max_age_seconds'])
                uncertainty = tuple(dict.fromkeys(('uncalibrated','source_age_and_reliability_reduce_support','direct_state:' + direct_state,*source.uncertainty)))
                inferences.append(InferenceObservation(target,InformationKind.INFERRED,now,support,rule,(best.evidence,),
                    ('qualitative_cross_modal_cue','no_identity_or_exact_location'),uncertainty))
            else:
                warnings = tuple(dict.fromkeys((reason,'direct_state:' + direct_state,*source.disagreement,
                    *(target_assessment.disagreement if target_assessment is not None else ()))))
                inferences.append(InferenceObservation(target,InformationKind.UNKNOWN,now,None,None,(),('no_identity_or_exact_location',),warnings))
        return MissingSensorReport(now,tuple(inferences),tuple(reconstructions))


class MissingSensorPipeline:
    def __init__(self, fusion_pipeline, engine=None):
        self.fusion_pipeline = fusion_pipeline
        self.engine = engine or MissingSensorEngine()
    def read(self):
        item = self.fusion_pipeline.read()
        return None if item is None else MissingSensorObservation(item,self.engine.assess(item))
    def close(self): self.fusion_pipeline.close()
    def __enter__(self): return self
    def __exit__(self,*args): self.close()
