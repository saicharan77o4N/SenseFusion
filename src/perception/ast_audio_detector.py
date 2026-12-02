"""Experimental AST backend accepting the existing audio selection interface."""
import hashlib
import json
import math
from pathlib import Path
import time

import numpy as np

from .audio_detector import AudioEvidence, AudioPrediction


class _ASTRunner:
    def __init__(self, path, config, device):
        import torch
        from transformers import ASTFeatureExtractor, ASTForAudioClassification
        path=Path(path)
        for name,key in (('model.safetensors','model_sha256'),('config.json','config_sha256'),('preprocessor_config.json','preprocessor_sha256')):
            if hashlib.sha256((path/name).read_bytes()).hexdigest()!=config[key]:
                raise ValueError(f'AST artifact checksum mismatch: {name}')
        if device=='cuda' and not torch.cuda.is_available():
            raise RuntimeError('CUDA requested but unavailable')
        self.torch,self.device=torch,device
        self.extractor=ASTFeatureExtractor.from_pretrained(path,local_files_only=True,trust_remote_code=False)
        self.model=ASTForAudioClassification.from_pretrained(path,local_files_only=True,use_safetensors=True,trust_remote_code=False).eval().to(device)
        self.labels=tuple(self.model.config.id2label[i] for i in range(len(self.model.config.id2label)))
        self.last_gpu_peak_bytes=None

    def __call__(self, samples):
        torch=self.torch
        # Original AST AudioSet loader removes waveform-wide DC before fbank.
        centered=samples - np.mean(samples,dtype=np.float64)
        features=self.extractor(centered.astype(np.float32),sampling_rate=16000,return_tensors='pt').input_values
        if self.device=='cuda': torch.cuda.reset_peak_memory_stats()
        with torch.inference_mode():
            scores=torch.sigmoid(self.model(input_values=features.to(self.device)).logits).cpu().numpy()[0]
        if self.device=='cuda': self.last_gpu_peak_bytes=torch.cuda.max_memory_allocated()
        return scores


class ASTAudioDetector:
    """Process AudioSelection with a single local AST model and causal context.

    A longer AudioSensor window provides more context; short windows are padded
    by the model's extractor. Instantiate again after replay restart.
    """
    def __init__(self, config_path=None, *, runner=None):
        root=Path(__file__).resolve().parents[2]
        path=Path(config_path) if config_path else root/'config/ast_audio_perception.json'
        self.config=json.loads(path.read_text(encoding='utf-8'))
        cfg=self.config
        if cfg['device'] not in ('cpu','cuda') or not isinstance(cfg['context_seconds'],(int,float)) or not 0.975<=cfg['context_seconds']<=10:
            raise ValueError('Invalid AST device or causal context')
        if not isinstance(cfg['thresholds'],dict) or not cfg['thresholds'] or any(not isinstance(k,str) or not k or isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not 0<=v<=1 for k,v in cfg['thresholds'].items()):
            raise ValueError('Invalid AST thresholds')
        start=time.perf_counter()
        model_path=Path(cfg['model_path'])
        if not model_path.is_absolute(): model_path=root/model_path
        self.runner=runner if runner is not None else _ASTRunner(model_path,cfg,cfg['device'])
        self.labels=tuple(self.runner.labels)
        if len(self.labels)!=527 or len(set(self.labels))!=527 or set(cfg['thresholds'])-set(self.labels):
            raise ValueError('Unexpected AST class mapping')
        self.indices={label:self.labels.index(label) for label in cfg['thresholds']}
        self.model_loading_ms=(time.perf_counter()-start)*1000
        self.last={}

    def process(self, selection):
        if selection is None or selection.window is None: return AudioEvidence('unavailable')
        w=selection.window
        meta=dict(sensor_id=w.sensor_id,window_id=w.window_id,source_start_seconds=w.start_timestamp,
                  source_end_seconds=w.end_timestamp,mission_end_seconds=w.mission_end_timestamp,
                  age_seconds=selection.age_seconds,provenance=dict(w.provenance),model_sha256=self.config['model_sha256'])
        limits=('Experimental AST scores are not proof of distress, identity, location, fire or collapse',
                'Short context is padded; frontend parity was checked on a limited set')
        if selection.state=='stale': return AudioEvidence('stale',**meta,uncertainty=limits)
        if selection.state not in ('new','previous'): return AudioEvidence('invalid',**meta,error='Invalid selection state',uncertainty=limits)
        a=w.samples
        if (not w.sensor_id or not w.window_id or w.sample_rate!=16000 or not isinstance(a,np.ndarray) or a.dtype!=np.float32 or a.ndim!=1 or a.size<15600 or not np.isfinite(a).all() or np.any(np.abs(a)>1) or
            not all(isinstance(x,(int,float)) and math.isfinite(x) for x in (w.start_timestamp,w.end_timestamp,w.timeline_offset,selection.age_seconds)) or selection.age_seconds<0 or
            not math.isclose(w.end_timestamp-w.start_timestamp,a.size/16000,abs_tol=1e-6)):
            return AudioEvidence('invalid',**meta,error='Invalid audio samples or timing',uncertainty=limits)
        previous=self.last.get(w.sensor_id)
        if previous and previous[0]==w.window_id:
            if previous[1]!=w.end_timestamp: return AudioEvidence('invalid',**meta,error='Window ID changed timing',uncertainty=limits)
            return AudioEvidence('repeated',**meta,uncertainty=limits)
        if previous and w.end_timestamp<=previous[1]: return AudioEvidence('invalid',**meta,error='Window timing moved backwards',uncertainty=limits)
        try:
            samples=np.ascontiguousarray(a[-round(self.config['context_seconds']*16000):])
            start=time.perf_counter()
            scores=np.asarray(self.runner(samples))
            elapsed=(time.perf_counter()-start)*1000
            if scores.shape!=(527,) or not np.isfinite(scores).all() or np.any(scores<0) or np.any(scores>1): raise ValueError('Invalid AST output')
            predictions=tuple(AudioPrediction(i,label,float(scores[i]),float(self.config['thresholds'][label])) for label,i in self.indices.items() if scores[i]>=self.config['thresholds'][label])
            self.last[w.sensor_id]=(w.window_id,w.end_timestamp)
            return AudioEvidence('success',**meta,model_input_start_seconds=w.end_timestamp-len(samples)/16000,
                                 predictions=predictions,raw_scores=tuple(float(x) for x in scores),latency_ms=elapsed,uncertainty=limits)
        except Exception as exc:
            return AudioEvidence('error',**meta,error=f'{type(exc).__name__}: {exc}',uncertainty=limits)
