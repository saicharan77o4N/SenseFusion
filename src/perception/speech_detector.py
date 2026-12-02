"""Optional, conservative staged-speech cues; not a rescue confirmation system."""
from dataclasses import dataclass, replace
import hashlib
import json
import math
from pathlib import Path
import re
import time

import numpy as np


def normalize_phrase(text):
    text=text.lower().replace('’',"'").replace("i'm",'i am').replace("can't",'cannot').replace("don't",'do not')
    return ' '.join(re.sub(r'[^a-z0-9]+',' ',text).split())


def match_distress(text, positive, negative):
    """Match explicit English phrases; negated or drill phrases suppress cues."""
    text=' '+normalize_phrase(text)+' '
    if any(' '+normalize_phrase(x)+' ' in text for x in negative):return ()
    return tuple(x for x in positive if ' '+normalize_phrase(x)+' ' in text)


@dataclass(frozen=True)
class SpeechSegment:
    text: str
    start_seconds: float
    end_seconds: float
    avg_logprob: float
    no_speech_probability: float
    compression_ratio: float
    accepted: bool
    matched_phrases: tuple


@dataclass(frozen=True)
class SpeechEvidence:
    status: str
    window_id: str = None
    sensor_id: str = None
    source_start_seconds: float = None
    source_end_seconds: float = None
    age_seconds: float = None
    provenance: dict = None
    segments: tuple = ()
    possible_distress: bool = False
    latency_ms: float = None
    model_sha256: str = None
    error: str = None
    limitations: tuple = ('Staged demonstration cue; not confirmation of distress, location or identity',
                          'VAD, transcription confidence and phrase matching can miss or hallucinate speech')


class SpeechDetector:
    """CPU INT8 Whisper with VAD and periodic checks independent of speech hints."""
    def __init__(self, config_path=None, *, transcriber=None):
        root=Path(__file__).resolve().parents[2]
        path=Path(config_path) if config_path else root/'config/speech_perception.json'
        self.config=json.loads(path.read_text(encoding='utf-8')); c=self.config
        for key in ('periodic_seconds','minimum_interval_seconds','min_avg_logprob','max_no_speech_probability','max_compression_ratio'):
            if isinstance(c[key],bool) or not isinstance(c[key],(int,float)) or not math.isfinite(c[key]):raise ValueError(f'Invalid {key}')
        if c['periodic_seconds']<=0 or not 0<c['minimum_interval_seconds']<=c['periodic_seconds'] or not 0<=c['max_no_speech_probability']<=1 or c['max_compression_ratio']<=0:raise ValueError('Invalid speech settings')
        if c['language']!='en' or any(not isinstance(c[k],list) or not c[k] or any(not isinstance(x,str) or not x.strip() for x in c[k]) for k in ('distress_phrases','negative_phrases')):raise ValueError('Invalid English phrases')
        started=time.perf_counter()
        if transcriber is None:
            model=Path(c['model_path']);model=model if model.is_absolute() else root/model
            hashes={'model.bin':c['model_sha256'],'config.json':'56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a',
                    'tokenizer.json':'fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab',
                    'vocabulary.txt':'34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913'}
            for name,expected in hashes.items():
                if hashlib.sha256((model/name).read_bytes()).hexdigest()!=expected:raise ValueError(f'Whisper artifact checksum mismatch: {name}')
            from faster_whisper import WhisperModel
            transcriber=WhisperModel(str(model),device='cpu',compute_type='int8',cpu_threads=2,local_files_only=True)
        self.transcriber=transcriber;self.model_loading_ms=(time.perf_counter()-started)*1000
        self.last_attempt=None;self.last_window=None;self.last_query=None

    def process(self, timestamp_seconds, selection, *, speech_hint=False):
        """Transcribe when hinted or periodically; no annotation data is read."""
        now=timestamp_seconds
        if isinstance(now,bool) or not isinstance(now,(int,float)) or not math.isfinite(now):raise ValueError('Invalid timestamp')
        if self.last_query is not None and now<self.last_query:raise ValueError('Replay must be monotonic')
        self.last_query=now
        if selection is None or selection.window is None:return SpeechEvidence('unavailable')
        w=selection.window
        meta=dict(window_id=w.window_id,sensor_id=w.sensor_id,source_start_seconds=w.start_timestamp,
                  source_end_seconds=w.end_timestamp,age_seconds=selection.age_seconds,provenance=dict(w.provenance),model_sha256=self.config['model_sha256'])
        if selection.state=='stale':return SpeechEvidence('stale',**meta)
        a=w.samples
        if (selection.state not in ('new','previous') or not w.sensor_id or not w.window_id or w.sample_rate!=16000 or
            not isinstance(a,np.ndarray) or a.dtype!=np.float32 or a.ndim!=1 or a.size<8000 or not np.isfinite(a).all() or np.any(np.abs(a)>1) or
            selection.age_seconds is None or not math.isfinite(selection.age_seconds) or selection.age_seconds<0 or
            not math.isclose(w.end_timestamp-w.start_timestamp,a.size/16000,abs_tol=1e-6) or
            not math.isclose(now-w.mission_end_timestamp,selection.age_seconds,abs_tol=1e-6,rel_tol=1e-9)):
            return SpeechEvidence('invalid',**meta,error='Invalid samples or audio timing')
        if self.last_window==(w.sensor_id,w.window_id):return SpeechEvidence('repeated',**meta)
        if self.last_attempt is not None:
            elapsed=now-self.last_attempt
            if elapsed<self.config['minimum_interval_seconds'] or (not speech_hint and elapsed<self.config['periodic_seconds']):return SpeechEvidence('skipped',**meta)
        self.last_attempt=now;self.last_window=(w.sensor_id,w.window_id)
        start=time.perf_counter()
        try:
            segments,info=self.transcriber.transcribe(np.ascontiguousarray(a),language='en',beam_size=1,
                vad_filter=True,vad_parameters={'min_silence_duration_ms':500},condition_on_previous_text=False)
            result=[];invalid_segments=0
            for s in segments:
                fields=(s.start,s.end,s.avg_logprob,s.no_speech_prob,s.compression_ratio)
                if any(not math.isfinite(v) for v in fields) or s.start<0 or s.end<s.start or s.end>len(a)/16000+1e-6:
                    invalid_segments+=1
                    continue
                accepted=s.avg_logprob>=self.config['min_avg_logprob'] and s.no_speech_prob<=self.config['max_no_speech_probability'] and s.compression_ratio<=self.config['max_compression_ratio']
                phrases=match_distress(s.text,self.config['distress_phrases'],self.config['negative_phrases']) if accepted else ()
                result.append(SpeechSegment(s.text,w.mission_start_timestamp+s.start,w.mission_start_timestamp+s.end,
                    s.avg_logprob,s.no_speech_prob,s.compression_ratio,accepted,phrases))
            # A negation can be split across Whisper segments. Suppress cues for
            # the whole window when a configured negative phrase is present.
            joined=' '+' '.join(normalize_phrase(s.text) for s in result)+' '
            if any(' '+normalize_phrase(x)+' ' in joined for x in self.config['negative_phrases']):
                result=[replace(s,matched_phrases=()) for s in result]
            status=('partial' if invalid_segments and result else 'error' if invalid_segments else
                    'success' if any(s.accepted for s in result) else 'uncertain' if result else 'no_speech')
            message=f'{invalid_segments} out-of-range transcription segment(s) discarded' if invalid_segments else None
            return SpeechEvidence(status,**meta,segments=tuple(result),possible_distress=any(s.matched_phrases for s in result),error=message,latency_ms=(time.perf_counter()-start)*1000)
        except Exception as exc:return SpeechEvidence('error',**meta,error=f'{type(exc).__name__}: {exc}',latency_ms=(time.perf_counter()-start)*1000)
