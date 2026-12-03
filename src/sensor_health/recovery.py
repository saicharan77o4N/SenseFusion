"""Stateful provisional recovery factors; no detector or sensor calibration."""
from dataclasses import dataclass, replace
from enum import Enum
import json
import math
from pathlib import Path

from .models import HealthAspect, HealthDomain, HealthState
from .reliability import Eligibility


class RecoveryState(str, Enum):
    NORMAL = 'normal'
    UNAVAILABLE = 'unavailable'
    RECOVERING = 'recovering'
    RESTORED = 'restored'


@dataclass(frozen=True)
class RecoveryObservation:
    sensor_id: str
    modality: str
    metric: str | None
    timestamp_seconds: float
    state: RecoveryState
    base_reliability: float | None
    recovery_factor: float
    effective_reliability: float | None
    distinct_samples: int
    healthy_seconds: float
    generation: int
    reasons: tuple


@dataclass(frozen=True)
class RecoveryReport:
    timestamp_seconds: float
    observations: tuple
    reasons: tuple = ()


@dataclass
class _State:
    sensor_id: str
    state: RecoveryState = RecoveryState.NORMAL
    generation: int = 0
    watermark: float | None = None
    last_stamp: float | None = None
    first_recovery_stamp: float | None = None
    count: int = 0
    quality_blocked: bool = False


class RecoveryMonitor:
    """Track unique source timestamps; elapsed time advances on new samples only."""
    def __init__(self, config_path=None):
        path = Path(config_path) if config_path else Path(__file__).resolve().parents[2]/'config/recovery.json'
        cfg = json.loads(path.read_text(encoding='utf-8'))
        if cfg.get('schema_version') != 1 or set(cfg['requirements']) != {'rgb','thermal','audio','gas','temperature'}:
            raise ValueError('Invalid recovery configuration')
        self.requirements = cfg['requirements']
        for settings in self.requirements.values():
            if (set(settings) != {'distinct_samples','healthy_seconds','max_sample_gap_seconds'} or type(settings['distinct_samples']) is not int or settings['distinct_samples'] < 2 or
                    any(isinstance(settings[k],bool) or not isinstance(settings[k],(int,float)) or not math.isfinite(settings[k]) or settings[k] <= 0 for k in ('healthy_seconds','max_sample_gap_seconds'))):
                raise ValueError('Invalid recovery requirements')
        self._states = {}
        self._last_time = None

    @staticmethod
    def _source(perception, modality):
        env = perception.mission.environment
        if modality in ('rgb','thermal'):
            value = env.video.frames.get(modality)
            stamp = getattr(value,'timestamp_seconds',None)
        elif modality == 'audio':
            value = perception.mission.audio
            stamp = getattr(value,'mission_end_timestamp',None)
        else:
            value = getattr(env,modality,None)
            stamp = getattr(value,'timestamp_seconds',None)
        return value, stamp

    def _source_for_sensor(self, perception, modality, sensor_id):
        value, stamp = self._source(perception, modality)
        if modality in ('rgb', 'thermal') and value is not None:
            health = getattr(perception, 'health', None)
            observations = () if health is None else health.observations
            matches = [o for o in observations if o.sensor_id == sensor_id and o.modality == modality and
                       o.domain == HealthDomain.PHYSICAL_SENSOR and o.aspect == HealthAspect.FRESHNESS]
            stamp = matches[0].measurement_timestamp_seconds if len(matches) == 1 else None
        valid = (getattr(value, 'sensor_id', None) == sensor_id and isinstance(stamp, (int, float)) and
                 not isinstance(stamp, bool) and math.isfinite(stamp) and stamp <= perception.timestamp_seconds)
        return value, stamp, valid

    def _retain_watermark(self, state, perception, modality):
        _, stamp, valid = self._source_for_sensor(perception, modality, state.sensor_id)
        candidates = [x for x in (state.watermark, state.last_stamp, stamp if valid else None) if x is not None]
        if candidates:
            state.watermark = max(candidates)

    def assess(self, perception):
        now = perception.timestamp_seconds
        if isinstance(now,bool) or not isinstance(now,(int,float)) or not math.isfinite(now) or (self._last_time is not None and now < self._last_time):
            raise ValueError('Recovery times must be finite and nondecreasing')
        self._last_time = now
        base = perception.reliability
        if base is None or base.timestamp_seconds != now:
            # Losing the report breaks continuity; no old reliability is reused.
            unknown=[]
            for (modality,metric),s in self._states.items():
                if s.state != RecoveryState.UNAVAILABLE: s.generation += 1
                s.state=RecoveryState.UNAVAILABLE; s.count=0; s.first_recovery_stamp=None; s.quality_blocked=False
                self._retain_watermark(s,perception,modality)
                unknown.append(RecoveryObservation(s.sensor_id,modality,metric,now,s.state,None,0.,None,0,0.,s.generation,('base_reliability_unavailable',)))
            return None, RecoveryReport(now,tuple(unknown),('base_reliability_unavailable',))
        result, adjusted, seen = [], [], set()
        for r in base.observations:
            if r.domain != HealthDomain.PHYSICAL_SENSOR:
                adjusted.append(r); continue
            key=(r.modality,r.metric)
            seen.add(key)
            state=self._states.get(key)
            value,stamp,stamp_valid=self._source_for_sensor(perception,r.modality,r.sensor_id)
            if state is None:
                state=_State(r.sensor_id); self._states[key]=state
            elif state.sensor_id != r.sensor_id:
                state=_State(r.sensor_id,RecoveryState.UNAVAILABLE,state.generation+1,watermark=state.last_stamp)
                self._states[key]=state
            hard = (r.eligibility != Eligibility.ELIGIBLE or r.score is None or value is None or not stamp_valid or
                    getattr(value,'sensor_id',None) != r.sensor_id)
            if hard:
                if state.state != RecoveryState.UNAVAILABLE: state.generation += 1
                state.state=RecoveryState.UNAVAILABLE; state.count=0; state.first_recovery_stamp=None
                state.quality_blocked=False
                if state.last_stamp is not None: state.watermark=max(state.watermark if state.watermark is not None else state.last_stamp,state.last_stamp)
                if stamp_valid: state.watermark=max(state.watermark if state.watermark is not None else stamp,stamp)
                factor=0.; effective=0. if r.eligibility != Eligibility.UNKNOWN else None
                reasons=('current_evidence_excluded',)
            else:
                if state.state == RecoveryState.UNAVAILABLE:
                    state.state=RecoveryState.RECOVERING; state.count=0; state.first_recovery_stamp=None
                new = ((state.last_stamp is None or stamp > state.last_stamp) and
                       (state.watermark is None or stamp > state.watermark))
                if state.state == RecoveryState.RECOVERING:
                    req=self.requirements[r.modality]
                    gap_reset = (new and state.first_recovery_stamp is not None and state.last_stamp is not None and
                                 stamp-state.last_stamp > req['max_sample_gap_seconds'])
                    if gap_reset:
                        state.count=0; state.first_recovery_stamp=None; state.generation+=1
                    quality_bad = any(f.aspect == HealthAspect.SIGNAL_QUALITY and f.state in
                                      (HealthState.DEGRADED,HealthState.INVALID,HealthState.FAILED,HealthState.STALE,HealthState.UNAVAILABLE)
                                      for f in r.factors)
                    if quality_bad:
                        if not state.quality_blocked: state.generation += 1
                        state.quality_blocked=True; state.count=0; state.first_recovery_stamp=None
                        state.watermark=max(state.watermark if state.watermark is not None else stamp,stamp)
                    elif new:
                        state.quality_blocked=False
                        state.count+=1
                        if state.first_recovery_stamp is None: state.first_recovery_stamp=stamp
                        state.last_stamp=stamp
                    elapsed=0. if state.first_recovery_stamp is None else state.last_stamp-state.first_recovery_stamp
                    factor=min(1.,state.count/req['distinct_samples'],elapsed/req['healthy_seconds'])
                    if factor >= 1.:
                        state.state=RecoveryState.RESTORED
                    reasons=(('signal_quality_not_healthy',) if quality_bad else (('recovery_gap_reset',) if gap_reset else ('recovery_uses_distinct_source_timestamps',)))
                else:
                    if new:
                        state.last_stamp=stamp
                        if state.state == RecoveryState.RESTORED: state.state=RecoveryState.NORMAL
                    factor=1.; reasons=('normal_or_restored',)
                effective=r.score*factor
            elapsed=0. if state.first_recovery_stamp is None or state.last_stamp is None else max(0.,state.last_stamp-state.first_recovery_stamp)
            retained = (not hard and state.state == RecoveryState.RECOVERING and state.watermark is not None and stamp <= state.watermark)
            if retained:
                effective=0.
                reasons=(*reasons,'measurement_not_new_since_interruption')
            result.append(RecoveryObservation(r.sensor_id,r.modality,r.metric,now,state.state,r.score,factor,effective,state.count,elapsed,state.generation,reasons))
            eligibility = Eligibility.INELIGIBLE if (hard or retained) and r.eligibility == Eligibility.ELIGIBLE else r.eligibility
            adjusted.append(replace(r,score=effective,eligibility=eligibility))
        for key,state in self._states.items():
            if key in seen: continue
            if state.state != RecoveryState.UNAVAILABLE: state.generation += 1
            state.state=RecoveryState.UNAVAILABLE; state.count=0; state.first_recovery_stamp=None
            state.quality_blocked=False
            self._retain_watermark(state,perception,key[0])
            result.append(RecoveryObservation(state.sensor_id,key[0],key[1],now,state.state,None,0.,None,0,0.,state.generation,('sensor_report_missing',)))
        return replace(base,observations=tuple(adjusted)),RecoveryReport(now,tuple(result))


class RecoveryPipeline:
    """Wrap perception before fusion; the original base report stays in recovery."""
    def __init__(self, perception, monitor=None):
        self.perception=perception; self.monitor=monitor or RecoveryMonitor()
    def read(self):
        item=self.perception.read()
        if item is None: return None
        reliability,report=self.monitor.assess(item)
        return replace(item,reliability=reliability,recovery=report)
    def close(self): self.perception.close()
    def __enter__(self): return self
    def __exit__(self,*args): self.close()
