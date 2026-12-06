"""Validated local RGB-only missions using the recorded perception runtime."""
from dataclasses import replace
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

import cv2

from src.acquisition.video_sensor import SensorFrame
from .fire_source import RecordedFireSource
from .mission_runtime import MissionDefinition, MissionMode, MissionRuntime, MissionSample

STORE = Path(__file__).resolve().parents[2] / 'outputs/imported_missions'
IMPORT_ID = re.compile(r'import_[0-9a-f]{32}')
MAX_BYTES = 512 * 1024**2
NS = 1_000_000_000


def manifest(key, store=None):
    root = (store or STORE).resolve()
    if not IMPORT_ID.fullmatch(key):
        raise FileNotFoundError('Unknown imported mission')
    folder = (root / key).resolve()
    if folder.parent != root or (folder / 'rgb.mp4').resolve().parent != folder:
        raise FileNotFoundError('Imported recording is outside mission storage')
    path = folder / 'mission.json'
    if path.resolve().parent != folder or path.stat().st_size > 256 * 1024:
        raise FileNotFoundError('Invalid imported mission metadata')
    return json.loads(path.read_bytes()), folder / 'rgb.mp4'


def import_rgb(name, stream, length, store=None):
    name = name.strip()
    if not 1 <= len(name) <= 64 or not all(c.isprintable() for c in name):
        raise ValueError('Enter a mission name of 1–64 printable characters')
    if not 16 <= length <= MAX_BYTES:
        raise ValueError('Choose an MP4 file up to 512 MiB')
    root = store or STORE
    root.mkdir(parents=True, exist_ok=True)
    key = f'import_{uuid4().hex}'
    with TemporaryDirectory(prefix='validating-', dir=root) as temp:
        folder = Path(temp)
        video = folder / 'rgb.mp4'
        with video.open('wb') as target:
            prefix = stream.read(12)
            if len(prefix) != 12 or prefix[4:8] != b'ftyp':
                raise ValueError('Expected a readable MP4 container')
            target.write(prefix)
            remaining = length - 12
            while remaining:
                chunk = stream.read(min(1 << 20, remaining))
                if not chunk:
                    raise ValueError('Recording transfer ended early')
                target.write(chunk)
                remaining -= len(chunk)
        capture = cv2.VideoCapture(str(video))
        try:
            fps = capture.get(cv2.CAP_PROP_FPS)
            count = round(capture.get(cv2.CAP_PROP_FRAME_COUNT))
            width = round(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = round(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
            if not capture.isOpened() or not math.isfinite(fps) or not 5 <= fps <= 60 or not 0 < count / fps <= 120:
                raise ValueError('Use a decodable 5–60 fps MP4 with duration up to 120 seconds')
            if not 16 <= width <= 1920 or not 16 <= height <= 1080:
                raise ValueError('Use an MP4 no larger than 1920 × 1080 pixels')
            decisions, previous, origin = [], -1, None
            for index in range(count):
                if not capture.grab():
                    raise ValueError('Recording ended before its declared frame count')
                now = round(capture.get(cv2.CAP_PROP_POS_MSEC) * 1_000_000)
                if now <= previous:
                    raise ValueError('Recording does not expose strictly increasing decoded timestamps')
                origin = now if origin is None else origin
                relative = now - origin
                if not decisions or relative // 100_000_000 > decisions[-1][1] // 100_000_000:
                    if not capture.retrieve()[0]:
                        raise ValueError('Could not decode an RGB decision frame')
                    decisions.append((index, relative))
                previous = now
            duration_ns = previous - origin + round(NS / fps)
            if not 0 < duration_ns <= 120 * NS:
                raise ValueError('Decoded duration exceeds 120 seconds')
        finally:
            capture.release()
        metadata = dict(id=key, name=name, duration_ns=duration_ns, fps=fps, width=width, height=height, decisions=decisions)
        (folder / 'mission.json').write_text(json.dumps(metadata), encoding='utf-8')
        folder.rename(root / key)
    return {key: value for key, value in metadata.items() if key != 'decisions'}


class ImportedPipeline:
    failure_injector = None

    def __init__(self, path, decisions, perception):
        self.capture = cv2.VideoCapture(str(path))
        if not self.capture.isOpened():
            self.capture.release()
            raise ValueError('Imported RGB cannot be opened')
        self.decisions = decisions
        self.perception = perception
        self.index = 0
        self.frame_index = -1
        self.disabled = False

    def peek_decision_seconds(self):
        return self.decisions[self.index][1] / NS if self.index < len(self.decisions) else None

    def read(self):
        now = self.peek_decision_seconds()
        if now is None:
            return None
        target = self.decisions[self.index][0]
        self.index += 1
        while self.frame_index < target:
            if not self.capture.grab():
                raise ValueError('Imported video no longer matches its validated frame sequence')
            self.frame_index += 1
        frame = None
        if not self.disabled:
            ok, image = self.capture.retrieve()
            if not ok:
                raise ValueError('Unable to decode imported RGB frame')
            frame = SensorFrame('imported_rgb', target, now, image)
            frame.provenance = {'source': 'local_import', 'modality': 'recorded_rgb'}
        return self.perception.process(now, {'rgb': frame, 'thermal': None}, None)

    def close(self):
        self.capture.release()


class ImportedSource(RecordedFireSource):
    def set_operator_overrides(self, disabled):
        self._pipeline.disabled = 'rgb' in disabled

    def next_decision_timestamp_ns(self):
        time = self._pipeline.peek_decision_seconds()
        return None if time is None else round(time * NS)

    def recording_alignment(self):
        return None

    def advance(self):
        sample = super().advance()
        if sample is not None:
            self._current = replace(sample, data={**sample.data, 'configured_modalities': ['rgb']})
        return self._current


def create_imported_runtime(key, *, firewatch_backend='opencv_cpu', store=None, perception_factory=None):
    metadata, video = manifest(key, store)
    def factory(mission):
        from src.perception.fire_detector import FireDetector
        from src.perception.rgb_detector import RGBDetector
        from .ignite_perception import IgnitePerception
        root = Path(__file__).resolve().parents[2]
        perception = (perception_factory() if perception_factory else IgnitePerception(
            RGBDetector(root / 'config/perception.json'), FireDetector(root / 'config/fire_perception.json', backend=firewatch_backend)))
        pipeline = ImportedPipeline(video, metadata['decisions'], perception)
        return ImportedSource(mission, pipeline, provenance='local_rgb_import', include_video=True, perception=pipeline,
                              controllable_sensors=('rgb',), duration_ns=metadata['duration_ns'])
    return MissionRuntime(MissionDefinition(key, MissionMode.RECORDED_PERCEPTION), factory)
