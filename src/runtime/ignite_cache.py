"""Local cache of actual RGB detector outputs, keyed by exact IGNITE frames."""

from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
import sys

from src.perception.detection import Detection, DetectionResult


ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / 'outputs/ignite_perception_cache.json'
CONFIGS = ('config/perception.json', 'config/fire_perception.json')


def fingerprint(video, backend):
    digest = hashlib.sha256(f'ignite:rgb:v1:{backend}'.encode())
    for relative in (*CONFIGS, 'src/runtime/ignite_perception.py', 'src/perception/rgb_detector.py',
                     'src/perception/fire_detector.py'):
        path = ROOT / relative
        digest.update(path.read_bytes())
        if relative in CONFIGS:
            with (ROOT / json.loads(path.read_bytes())['model_path']).open('rb') as source:
                digest.update(hashlib.file_digest(source, 'sha256').digest())
    with Path(video).open('rb') as source:
        digest.update(hashlib.file_digest(source, 'sha256').digest())
    return digest.hexdigest()


def load_cache(video, backend, path=CACHE):
    if not path.is_file() or path.stat().st_size > 16 * 1024**2:
        return {}
    try:
        data = json.loads(path.read_bytes())
        if data['identity'] == fingerprint(video, backend):
            return data['frames']
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {}


class CachedDetector:
    def __init__(self, detector, rows):
        self.detector = detector
        self.interval = detector.detector.interval
        self.rows = rows
        self.previous = None
        self.hits = 0

    def infer(self, frame):
        now = frame.timestamp_seconds
        if self.previous is not None and now - self.previous < self.interval - 1e-9:
            return DetectionResult('skipped')
        try:
            row = self.rows[str(frame.frame_index)]
            if row['sensor_id'] != frame.sensor_id or row['timestamp'] != now:
                raise ValueError('Frame identity mismatch')
            detections = tuple(replace(Detection(**entry), bbox_xyxy=tuple(entry['bbox_xyxy']),
                model_provenance={**entry['model_provenance'], 'inference_source': 'precomputed_rgb'})
                for entry in row['detections'])
            if any(det.sensor_id != frame.sensor_id or det.timestamp_seconds != now for det in detections):
                raise ValueError('Detection frame identity mismatch')
            result = DetectionResult('success', detections)
            self.hits += 1
        except (KeyError, ValueError, TypeError):
            result = self.detector.infer(frame)
        if result.status == 'success':
            self.previous = now
        return result


def prepare(root, backend='opencv_cpu'):
    import cv2
    from src.acquisition.ignite import IgniteClip
    from src.acquisition.video_sensor import SensorFrame
    from src.perception.fire_detector import FireDetector
    from src.perception.rgb_detector import RGBDetector
    from src.runtime.ignite_perception import IgniteFireDetector, IgnitePersonDetector

    cv2.setNumThreads(4)
    clip = IgniteClip(root)
    identity = fingerprint(clip.rgb_path, backend)
    models = {'person': IgnitePersonDetector(RGBDetector(ROOT / CONFIGS[0])),
              'fire': IgniteFireDetector(FireDetector(ROOT / CONFIGS[1], backend=backend))}
    capture = cv2.VideoCapture(str(clip.rgb_path))
    rows = {name: {} for name in models}
    try:
        for index in range(2250):
            if not capture.grab():
                raise ValueError(f'Unable to read RGB frame {index}')
            due = [name for name, divisor in (('person', 6), ('fire', 15)) if index % divisor == 0]
            if not due:
                continue
            ok, pixels = capture.retrieve()
            if not ok:
                raise ValueError(f'Unable to decode RGB frame {index}')
            stamp = (index * 1_000_000_000 // 30) / 1e9
            frame = SensorFrame('ignite_rgb', index, stamp, pixels)
            for name in due:
                result = models[name].infer(frame)
                if result.status != 'success':
                    raise RuntimeError(f'{name} frame {index}: {result.status} {result.error}')
                rows[name][str(index)] = dict(sensor_id=frame.sensor_id, timestamp=stamp,
                    detections=[asdict(item) for item in result.detections])
    finally:
        capture.release()
    CACHE.parent.mkdir(exist_ok=True)
    temp = CACHE.with_suffix('.tmp')
    temp.write_text(json.dumps(dict(identity=identity, frames=rows), allow_nan=False), encoding='utf-8')
    temp.replace(CACHE)
    return CACHE


if __name__ == '__main__':
    print(prepare(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else 'opencv_cpu'))
