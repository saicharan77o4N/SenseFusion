"""Causal comparison of issued reconstructions with later returned observations."""
from collections import OrderedDict, deque
from dataclasses import dataclass, replace
import json
import math
from pathlib import Path

from src.sensor_health import Eligibility, HealthDomain
from .missing import InformationKind, MissingSensorObservation, MissingSensorEngine


@dataclass(frozen=True)
class PredictionRecord:
    metric: str
    sensor_id: str
    issued_seconds: float
    target_seconds: float
    value: float
    uncertainty_range: tuple


@dataclass(frozen=True)
class PredictionComparison:
    prediction: PredictionRecord
    observed_timestamp_seconds: float
    comparison_timestamp_seconds: float
    observed_value: float
    signed_error: float
    absolute_error: float


@dataclass(frozen=True)
class CalibrationMetric:
    metric: str
    comparison_count: int
    mean_signed_error: float | None
    mae: float | None
    rmse: float | None
    uncertainty_adjustment: float
    sensor_id: str | None = None


@dataclass(frozen=True)
class CalibrationReport:
    timestamp_seconds: float
    comparisons: tuple
    metrics: tuple
    pending_predictions: int


@dataclass(frozen=True)
class RecalibratedObservation:
    original: MissingSensorObservation
    adjusted: object
    calibration: CalibrationReport


class PredictionCalibrator:
    """Bounded matches only: observed source time must equal prediction target."""
    def __init__(self, config_path=None):
        root=Path(__file__).resolve().parents[2]
        path=Path(config_path) if config_path else root/'config/recovery.json'
        cfg=json.loads(path.read_text(encoding='utf-8'))
        if cfg.get('schema_version') != 1: raise ValueError('Invalid calibration schema')
        c=cfg['calibration']; self.config=c
        if type(c['record_capacity']) is not int or type(c['minimum_comparisons']) is not int or not 1 <= c['minimum_comparisons'] <= c['record_capacity']:
            raise ValueError('Invalid calibration history lengths')
        for name in ('timestamp_tolerance_seconds','max_match_delay_seconds'):
            value=c[name]
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value < 0:
                raise ValueError('Invalid matching configuration')
        if set(c['max_adjustment']) != set(MissingSensorEngine.METRICS): raise ValueError('Invalid metric adjustment caps')
        for value in c['max_adjustment'].values():
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value < 0: raise ValueError('Invalid adjustment cap')
        self.ranges=json.loads((root/'config/missing_sensor.json').read_text(encoding='utf-8'))['ranges']
        self.pending=OrderedDict(); self.finished=OrderedDict()
        self.comparisons={k:deque(maxlen=c['record_capacity']) for k in MissingSensorEngine.METRICS}
        self._last_time=None

    @staticmethod
    def _eligible_observation(item, estimate):
        perception=item.fused.perception
        metric=estimate.metric
        if metric not in MissingSensorEngine.METRICS or estimate.kind != InformationKind.OBSERVED or len(estimate.source_timestamps) != 1:
            return False
        if 'direct_evidence_conflict' in estimate.reasons: return False
        modality=MissingSensorEngine.METRICS[metric][1]
        env=perception.mission.environment; reading=getattr(env,modality,None)
        if reading is None or getattr(env,modality+'_state',None) != 'current': return False
        stamp=estimate.source_timestamps[0]
        if (not isinstance(stamp,(int,float)) or isinstance(stamp,bool) or not math.isfinite(stamp) or stamp>perception.timestamp_seconds or
                estimate.sensor_id != reading.sensor_id or reading.timestamp_seconds != stamp or reading.measurements.get(metric) != estimate.value): return False
        rel=perception.reliability
        if rel is None or rel.timestamp_seconds != perception.timestamp_seconds: return False
        matches=[r for r in rel.observations if r.domain == HealthDomain.PHYSICAL_SENSOR and r.modality == modality and r.sensor_id == reading.sensor_id and r.metric == (metric if modality=='gas' else None)]
        return len(matches)==1 and matches[0].eligibility == Eligibility.ELIGIBLE

    def assess(self, item):
        if not isinstance(item,MissingSensorObservation): raise TypeError('Expected MissingSensorObservation')
        now=item.missing.timestamp_seconds
        if (isinstance(now,bool) or not isinstance(now,(int,float)) or not math.isfinite(now) or
                item.fused.perception.timestamp_seconds != now or item.fused.fusion.timestamp_seconds != now or
                (self._last_time is not None and now < self._last_time)):
            raise ValueError('Calibration requires consistent nondecreasing timestamps')
        self._last_time=now
        matched=[]; cap=self.config['record_capacity']; tol=self.config['timestamp_tolerance_seconds']
        for key,p in list(self.pending.items()):
            if now-p.target_seconds > self.config['max_match_delay_seconds']:
                del self.pending[key]
        for observation in item.missing.reconstructions:
            if not self._eligible_observation(item,observation): continue
            stamp=observation.source_timestamps[0]
            for key,p in list(self.pending.items()):
                if (p.metric == observation.metric and p.sensor_id == observation.sensor_id and now > p.issued_seconds and
                        math.isclose(stamp,p.target_seconds,rel_tol=0,abs_tol=tol)):
                    error=observation.value-p.value
                    comparison=PredictionComparison(p,stamp,now,observation.value,error,abs(error))
                    self.comparisons[p.metric].append(comparison); matched.append(comparison)
                    del self.pending[key]; self.finished[key]=True
                    while len(self.finished)>cap: self.finished.popitem(last=False)
        metrics=[]; adjustments={}
        sensor_ids={entry.metric:entry.sensor_id for entry in item.missing.reconstructions}
        for metric,records in self.comparisons.items():
            sensor_id=sensor_ids.get(metric)
            errors=[x.signed_error for x in records if sensor_id is not None and x.prediction.sensor_id == sensor_id]
            mae=sum(abs(e) for e in errors)/len(errors) if errors else None
            rmse=math.sqrt(sum(e*e for e in errors)/len(errors)) if errors else None
            mean=sum(errors)/len(errors) if errors else None
            adjustment=min(self.config['max_adjustment'][metric],mae) if len(errors)>=self.config['minimum_comparisons'] else 0.
            metrics.append(CalibrationMetric(metric,len(errors),mean,mae,rmse,adjustment,sensor_id)); adjustments[metric]=adjustment
        output=[]
        for prediction in item.missing.reconstructions:
            if (prediction.metric in MissingSensorEngine.METRICS and prediction.kind == InformationKind.INFERRED and
                    isinstance(prediction.value,(int,float)) and not isinstance(prediction.value,bool) and math.isfinite(prediction.value) and
                    isinstance(prediction.uncertainty_range,tuple) and len(prediction.uncertainty_range)==2 and
                    all(isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) for x in prediction.uncertainty_range) and
                    prediction.uncertainty_range[0] <= prediction.value <= prediction.uncertainty_range[1] and
                    prediction.sensor_id and prediction.sources and
                    all(s.sensor_id == prediction.sensor_id and isinstance(s.timestamp_seconds,(int,float)) and
                        not isinstance(s.timestamp_seconds,bool) and math.isfinite(s.timestamp_seconds) and s.timestamp_seconds <= now for s in prediction.sources)):
                delta=adjustments[prediction.metric]
                if delta:
                    lower,upper=prediction.uncertainty_range; bounds=self.ranges[prediction.metric]
                    prediction=replace(prediction,uncertainty_range=(max(bounds[0],lower-delta),min(bounds[1],upper+delta)),
                                       reasons=(*prediction.reasons,f'provisional_mae_adjustment={delta:g}'))
                record=PredictionRecord(prediction.metric,prediction.sensor_id,now,now,prediction.value,tuple(prediction.uncertainty_range))
                key=(record.metric,record.sensor_id,record.target_seconds)
                if key not in self.pending and key not in self.finished:
                    self.pending[key]=record
                    while len(self.pending)>cap: self.pending.popitem(last=False)
            output.append(prediction)
        return RecalibratedObservation(item,replace(item.missing,reconstructions=tuple(output)),CalibrationReport(now,tuple(matched),tuple(metrics),len(self.pending)))


class RecalibrationPipeline:
    def __init__(self, missing_pipeline, calibrator=None):
        self.missing_pipeline=missing_pipeline; self.calibrator=calibrator or PredictionCalibrator()
    def read(self):
        item=self.missing_pipeline.read()
        return None if item is None else self.calibrator.assess(item)
    def close(self): self.missing_pipeline.close()
    def __enter__(self): return self
    def __exit__(self,*args): self.close()
