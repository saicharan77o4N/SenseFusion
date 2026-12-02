"""Coordinate acoustic classifiers without combining their confidence scores."""
from dataclasses import dataclass
import json
import math
from pathlib import Path
import time

from .audio_detector import AudioDetector, AudioEvidence
from .ast_audio_detector import ASTAudioDetector


@dataclass(frozen=True)
class AcousticMatch:
    category: str
    model: str
    label: str
    score: float
    threshold: float
    window_id: str
    source_start_seconds: float
    source_end_seconds: float
    mission_window_start_seconds: float
    mission_window_end_seconds: float
    model_sha256: str
    provenance: dict


@dataclass(frozen=True)
class AcousticEvent:
    event_id: str
    category: str
    is_new: bool
    first_observation_seconds: float
    last_observation_seconds: float
    evidence: tuple


@dataclass(frozen=True)
class AcousticObservation:
    timestamp_seconds: float
    yamnet: AudioEvidence
    ast: AudioEvidence
    matches: tuple
    events: tuple
    latency_ms: float
    limitations: tuple


class AcousticPerception:
    """Process two causal window streams, preserving independent model evidence.

    YAMNet is called at the caller's cadence. AST is limited by its source
    timestamps and needs a full configured context. Event IDs coalesce positive
    observations within a gap; this is not source separation or event counting.
    """
    def __init__(self, config_path=None, *, yamnet=None, ast=None):
        path=Path(config_path) if config_path else Path(__file__).resolve().parents[2]/'config/acoustic_perception.json'
        self.config=json.loads(path.read_text(encoding='utf-8'))
        cfg=self.config
        for key in ('ast_inference_hz','ast_min_context_seconds','event_gap_seconds'):
            value=cfg[key]
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<=0:raise ValueError(f'Invalid {key}')
        if not isinstance(cfg['rules'],dict) or not cfg['rules']:raise ValueError('Acoustic rules required')
        for category,models in cfg['rules'].items():
            if not isinstance(category,str) or not category or not isinstance(models,dict) or not models or set(models)-{'yamnet','ast'}:raise ValueError('Invalid acoustic rules')
            for labels in models.values():
                if not isinstance(labels,dict) or not labels or any(not isinstance(k,str) or not k or isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not 0<=v<=1 for k,v in labels.items()):raise ValueError('Invalid acoustic thresholds')
        self.detectors={}
        self.load_errors={}
        for name,obj,factory in (('yamnet',yamnet,AudioDetector),('ast',ast,ASTAudioDetector)):
            try:self.detectors[name]=obj if obj is not None else factory()
            except Exception as exc:self.detectors[name]=None;self.load_errors[name]=f'{type(exc).__name__}: {exc}'
        for category,models in cfg['rules'].items():
            for name,labels in models.items():
                d=self.detectors[name]
                if d is not None and set(labels)-set(d.labels):raise ValueError(f'{category} contains unknown {name} labels')
        self.last_ast=None
        self.last_query=None
        self.active={}
        self.next_id=0

    def _run(self, name, selection, now):
        detector=self.detectors[name]
        if detector is None:return AudioEvidence('error',error=self.load_errors[name])
        if selection is None or selection.window is None:return AudioEvidence('unavailable')
        w=selection.window
        if selection.state=='stale':return AudioEvidence('stale',sensor_id=w.sensor_id,window_id=w.window_id,provenance=dict(w.provenance),age_seconds=selection.age_seconds)
        try:
            end=w.mission_end_timestamp
            if not math.isfinite(end) or end>now+1e-6:return AudioEvidence('invalid',error='Window ends after observation time')
            if (selection.age_seconds is None or not math.isfinite(selection.age_seconds) or selection.age_seconds<0 or
                not math.isclose(now-end,selection.age_seconds,abs_tol=1e-6,rel_tol=1e-9)):
                return AudioEvidence('invalid',error='Inconsistent audio window age')
            if name=='ast':
                if w.end_timestamp-w.start_timestamp+1e-9<self.config['ast_min_context_seconds']:
                    return AudioEvidence('insufficient_context',sensor_id=w.sensor_id,window_id=w.window_id)
                if self.last_ast is not None and end-self.last_ast < 1/self.config['ast_inference_hz']-1e-9:
                    return AudioEvidence('skipped',sensor_id=w.sensor_id,window_id=w.window_id)
                self.last_ast=end
            return detector.process(selection)
        except Exception as exc:return AudioEvidence('error',error=f'{type(exc).__name__}: {exc}')

    def process(self, timestamp_seconds, yamnet_selection=None, ast_selection=None):
        """Return current evidence and event IDs; no historical score is reused."""
        if isinstance(timestamp_seconds,bool) or not isinstance(timestamp_seconds,(int,float)) or not math.isfinite(timestamp_seconds):raise ValueError('Invalid playback timestamp')
        if self.last_query is not None and timestamp_seconds<self.last_query:raise ValueError('Playback must be monotonic; create a new instance on restart')
        self.last_query=timestamp_seconds
        started=time.perf_counter()
        outputs={name:self._run(name,selection,timestamp_seconds) for name,selection in (('yamnet',yamnet_selection),('ast',ast_selection))}
        found=[]
        for category,models in self.config['rules'].items():
            for name,labels in models.items():
                result=outputs[name]
                if result.status!='success':continue
                detector=self.detectors[name]
                for label,threshold in labels.items():
                    score=result.raw_scores[detector.labels.index(label)]
                    if score>=threshold:
                        offset=result.mission_end_seconds-result.source_end_seconds
                        found.append(AcousticMatch(category,name,label,score,threshold,result.window_id,
                            result.model_input_start_seconds,result.source_end_seconds,
                            result.model_input_start_seconds+offset,result.mission_end_seconds,result.model_sha256,dict(result.provenance)))
        events=[]
        for category in self.config['rules']:
            matches=tuple(item for item in found if item.category==category)
            if not matches:continue
            old=self.active.get(category)
            earliest=min(item.mission_window_start_seconds for item in matches)
            latest=max(item.mission_window_end_seconds for item in matches)
            # Even after a gap, overlap with previously contributing source audio
            # means this may be another prediction of the same acoustic event.
            new=old is None or (timestamp_seconds-old[2]>self.config['event_gap_seconds'] and earliest>old[3])
            if new:
                self.next_id+=1
                old=(f'acoustic-{self.next_id}',timestamp_seconds,timestamp_seconds,latest)
            updated=(old[0],old[1],timestamp_seconds,max(old[3],latest))
            self.active[category]=updated
            events.append(AcousticEvent(updated[0],category,new,updated[1],updated[2],matches))
        return AcousticObservation(timestamp_seconds,outputs['yamnet'],outputs['ast'],tuple(found),tuple(events),
            (time.perf_counter()-started)*1000,('Provisional independent model evidence, not a verified event or calibrated probability',
            'Temporal gap grouping merges overlapping predictions and can merge or split real events',
            'Audio alone cannot establish distress, survivor identity, location, fire or collapse'))
