"""YAMNet classification of causal, existing AudioWindow selections."""
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import time
import zipfile

import numpy as np


@dataclass(frozen=True)
class AudioPrediction:
    class_id: int
    label: str
    score: float
    threshold: float


@dataclass(frozen=True)
class AudioEvidence:
    status: str
    sensor_id: str = None
    window_id: str = None
    source_start_seconds: float = None
    source_end_seconds: float = None
    model_input_start_seconds: float = None
    mission_end_seconds: float = None
    age_seconds: float = None
    provenance: dict = None
    predictions: tuple = ()
    raw_scores: tuple = ()
    latency_ms: float = None
    model_sha256: str = None
    uncertainty: tuple = ()
    error: str = None


class AudioDetector:
    """Load one TFLite interpreter and classify each new complete window once.

    The input is the final 0.975 s of a complete 16 kHz AudioWindow; this
    requires no later samples. Create a new instance when restarting playback.
    """

    def __init__(self, config_path=None, *, interpreter_factory=None, labels=None):
        root = Path(__file__).resolve().parents[2]
        path = Path(config_path) if config_path else root / 'config/audio_perception.json'
        self.config = json.loads(path.read_text(encoding='utf-8'))
        cfg = self.config
        self.rate, self.count = cfg['sample_rate'], cfg['sample_count']
        if self.rate != 16000 or self.count != 15600:
            raise ValueError('This YAMNet artifact requires 15600 samples at 16 kHz')
        thresholds = cfg['thresholds']
        if not isinstance(thresholds, dict) or not thresholds or any(not isinstance(k, str) or not k or isinstance(v, bool) or not isinstance(v, (int,float)) or not math.isfinite(v) or not 0 <= v <= 1 for k,v in thresholds.items()):
            raise ValueError('Invalid class thresholds')
        model = Path(cfg['model_path'])
        if not model.is_absolute(): model = root / model
        start = time.perf_counter()
        if interpreter_factory is None:
            data = model.read_bytes()
            if hashlib.sha256(data).hexdigest() != cfg['model_sha256']:
                raise ValueError('YAMNet checksum mismatch')
            with zipfile.ZipFile(model) as z:
                labels = z.read('yamnet_label_list.txt').decode('utf-8').splitlines()
            try:
                from ai_edge_litert.interpreter import Interpreter
            except ImportError as exc:
                raise RuntimeError('Install the approved ai-edge-litert runtime to use YAMNet') from exc
            interpreter_factory = Interpreter
        if labels is None or len(labels) != 521 or len(set(labels)) != 521:
            raise ValueError('Expected 521 distinct model labels')
        self.labels = tuple(labels)
        if set(thresholds) - set(labels):
            raise ValueError('Configured label not in model class map')
        self.indices = {label: self.labels.index(label) for label in thresholds}
        self.interpreter = interpreter_factory(model_path=str(model), num_threads=1)
        self.interpreter.allocate_tensors()
        inputs, outputs = self.interpreter.get_input_details(), self.interpreter.get_output_details()
        if len(inputs) != 1 or tuple(inputs[0]['shape']) != (15600,) or inputs[0]['dtype'] != np.float32 or len(outputs) != 1 or tuple(outputs[0]['shape']) != (1, 521) or outputs[0]['dtype'] != np.float32:
            raise ValueError('Unexpected YAMNet input or output tensors')
        self.input_index, self.output_index = inputs[0]['index'], outputs[0]['index']
        self.model_loading_ms = (time.perf_counter() - start) * 1000
        self.last = {}

    def process(self, selection):
        """Classify a new AudioSelection; stale and previous windows are explicit."""
        if selection is None or selection.window is None:
            return AudioEvidence('unavailable')
        w = selection.window
        meta = dict(sensor_id=w.sensor_id, window_id=w.window_id, source_start_seconds=w.start_timestamp,
                    source_end_seconds=w.end_timestamp, mission_end_seconds=w.mission_end_timestamp,
                    age_seconds=selection.age_seconds, provenance=dict(w.provenance), model_sha256=self.config['model_sha256'])
        limits = ('Scores are uncalibrated classification outputs, not proof of a person, fire, distress, location or collapse',
                  'Synthetic mission audio is independent of the fire recording when provenance says simulated')
        if selection.state == 'stale':
            return AudioEvidence('stale', **meta, uncertainty=limits)
        if selection.state not in ('new', 'previous'):
            return AudioEvidence('invalid', **meta, uncertainty=limits, error='Invalid audio selection state')
        a = w.samples
        if (not w.sensor_id or not w.window_id or w.sample_rate != self.rate or not isinstance(a, np.ndarray)
            or a.dtype != np.float32 or a.ndim != 1 or a.size < self.count or not np.isfinite(a).all()
            or np.any(np.abs(a) > 1) or not all(isinstance(x, (int,float)) and math.isfinite(x) for x in (w.start_timestamp,w.end_timestamp,w.timeline_offset,selection.age_seconds))
            or selection.age_seconds < 0 or not math.isclose(w.end_timestamp-w.start_timestamp, a.size/self.rate, abs_tol=1e-6)):
            return AudioEvidence('invalid', **meta, uncertainty=limits, error='Invalid sample format, values or timing')
        previous = self.last.get(w.sensor_id)
        if previous and previous[0] == w.window_id:
            if previous[1] != w.end_timestamp:
                return AudioEvidence('invalid', **meta, uncertainty=limits, error='Window ID reused with changed timestamp')
            return AudioEvidence('repeated', **meta, uncertainty=limits)
        if previous and w.end_timestamp <= previous[1]:
            return AudioEvidence('invalid', **meta, uncertainty=limits, error='Window timestamps must increase; restart requires a new detector')
        try:
            samples = np.ascontiguousarray(a[-self.count:])
            start = time.perf_counter()
            self.interpreter.set_tensor(self.input_index, samples)
            self.interpreter.invoke()
            scores = np.asarray(self.interpreter.get_tensor(self.output_index))
            latency = (time.perf_counter() - start) * 1000
            if scores.shape != (1, 521) or not np.isfinite(scores).all() or np.any(scores < 0) or np.any(scores > 1):
                raise ValueError('Invalid YAMNet output scores')
            scores = scores[0]
            predictions = tuple(AudioPrediction(index, label, float(scores[index]), float(self.config['thresholds'][label]))
                for label,index in self.indices.items() if scores[index] >= self.config['thresholds'][label])
            self.last[w.sensor_id] = (w.window_id, w.end_timestamp)
            return AudioEvidence('success', **meta, model_input_start_seconds=w.end_timestamp - self.count/self.rate,
                predictions=predictions, raw_scores=tuple(float(x) for x in scores), latency_ms=latency, uncertainty=limits)
        except Exception as exc:
            return AudioEvidence('error', **meta, uncertainty=limits, error=f'{type(exc).__name__}: {exc}')
