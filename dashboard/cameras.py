"""Bounded presentation cache for published recorded fire footage."""

from dataclasses import dataclass
from math import isfinite
from time import monotonic_ns
from uuid import uuid4

from .overlays import IgniteRgbOverlays


CAMERAS = ("rgb", "thermal")
MAX_JPEG_BYTES = 512 * 1024
MAX_AGE_NS = 500_000_000
SUPERSEDED_LEASE_NS = 500_000_000


@dataclass(frozen=True)
class CameraSettings:
    width: int = 640
    height: int = 480
    quality: int = 75
    fps: int = 5

    def __post_init__(self):
        for value, maximum in ((self.width, 1920), (self.height, 1080),
                               (self.quality, 100), (self.fps, 5)):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError(f"Camera setting must be an integer between 1 and {maximum}")


def encode_jpeg(pixels, settings):
    import cv2

    height, width = pixels.shape[:2]
    scale = min(settings.width / width, settings.height / height, 1.)
    try:
        if scale < 1.:
            width, height = max(1, round(width * scale)), max(1, round(height * scale))
            pixels = cv2.resize(pixels, (width, height), interpolation=cv2.INTER_AREA)
        ok, jpeg = cv2.imencode(".jpg", pixels, [cv2.IMWRITE_JPEG_QUALITY, settings.quality])
    except cv2.error:
        return None
    if not ok or jpeg.nbytes > MAX_JPEG_BYTES:
        return None
    return jpeg.tobytes(), width, height


class CameraCache:
    def __init__(self, settings=CameraSettings(), *, clock=monotonic_ns):
        self.settings = settings
        self.clock = clock
        self.max_age_ns = MAX_AGE_NS
        self.thermal_hold_ns = None
        self.interval_ns = (1_000_000_000 + settings.fps - 1) // settings.fps
        self.ignite_rgb_overlays = IgniteRgbOverlays()
        self.clear()

    def clear(self):
        self.ignite_rgb_overlays.clear()
        self.mission = None
        self.decision_ns = None
        self.images = {}
        self.superseded = {}
        self.last_attempt = {}
        self.pending_evidence = {}
        self.tokens = {}
        self.refresh_after_ns = None

    def project(self, mission, decision_ns, frames, *, encode, overlays=None):
        if mission is None:
            self.clear()
            return None
        if self.mission != mission:
            self.clear()
        self.mission, self.decision_ns = mission, decision_ns
        self.refresh_after_ns = None
        by_camera = {name: (frame, aligned_ns) for name, frame, aligned_ns in frames}
        rows = {}
        for name in CAMERAS:
            state, metadata = self._project_camera(name, by_camera.get(name), decision_ns, encode, overlays)
            rows[name] = {"status": state, "frame": metadata}
        result = {"mission_id": mission.mission_id, "clock_id": mission.clock_id,
                "decision_timestamp_ns": decision_ns, "refresh_after_ns": self.refresh_after_ns,
                "feeds": rows}
        history = self.ignite_rgb_overlays
        if history.samples:
            _, _, width, height = history.binding
            result['ignite_rgb_overlays'] = dict(width=width, height=height, samples=history.samples)
        return result

    def _project_camera(self, name, candidate, decision_ns, encode, overlays):
        if candidate is None:
            self._discard(name)
            return "unavailable", None
        frame, aligned_ns = candidate
        pixels = frame.frame
        if (getattr(pixels, "ndim", None) not in (2, 3) or pixels.size == 0 or pixels.dtype.name != "uint8"
                or (pixels.ndim == 3 and pixels.shape[2] not in (1, 3, 4))
                or not isfinite(frame.timestamp_seconds) or frame.timestamp_seconds < 0
                or not 0 <= aligned_ns <= decision_ns):
            self._discard(name)
            return "unavailable", None
        metadata = {"sensor_id": frame.sensor_id, "frame_index": frame.frame_index,
                    "source_timestamp_seconds": frame.timestamp_seconds,
                    "source_timestamp_ns": round(frame.timestamp_seconds * 1_000_000_000),
                    "aligned_timestamp_ns": aligned_ns, "content_revision": frame.content_revision,
                    "original_width": pixels.shape[1], "original_height": pixels.shape[0],
                    "display_width": None, "display_height": None, "token": None}
        revision = frame.content_revision
        if f"|{name}:blackout:" in revision:
            state = "blackout"
        elif f"|{name}:frozen:" in revision or decision_ns - aligned_ns > self._age_limit(name):
            state = "stale"
        else:
            return self._eligible_image(name, pixels, metadata, decision_ns, encode, overlays)
        self._discard(name)
        return state, metadata

    def _discard(self, name):
        if name == 'rgb':
            self.ignite_rgb_overlays.clear()
        self.images.pop(name, None)
        self.superseded.pop(name, None)
        self.tokens.pop(name, None)
        self.pending_evidence.pop(name, None)

    def _age_limit(self, name):
        return (self.thermal_hold_ns or self.max_age_ns) if name == "thermal" else self.max_age_ns

    def _eligible_image(self, name, pixels, metadata, decision_ns, encode, overlays):
        self.tokens.pop(name, None)
        previous, jpeg = self.images.get(name, (None, None))
        if previous and (previous["sensor_id"] != metadata["sensor_id"]
                         or previous["content_revision"] != metadata["content_revision"]
                         or previous["original_width"] != metadata["original_width"]
                         or previous["original_height"] != metadata["original_height"]):
            self._discard(name)
            previous = None
        if previous and not 0 <= decision_ns - previous["aligned_timestamp_ns"] <= self._age_limit(name):
            self.images.pop(name, None)
            self.superseded.pop(name, None)
            previous = None
        frame_keys = ("frame_index", "source_timestamp_seconds", "aligned_timestamp_ns", "original_width", "original_height")
        same = previous is not None and all(previous[key] == metadata[key] for key in frame_keys)
        if not encode:
            self.pending_evidence.pop(name, None)
            if name == 'rgb':
                self.ignite_rgb_overlays.clear()
        elif not same:
            ignite = metadata["sensor_id"] in ("ignite_rgb", "ignite_thermal")
            groups = None if overlays is None else overlays(name, metadata)
            if name == 'rgb' and ignite:
                self.ignite_rgb_overlays.update(metadata, groups, self._age_limit(name))
            pending = self.pending_evidence.get(name)
            if pending is not None:
                candidate = pending[1]
                if (not 0 <= decision_ns - candidate["aligned_timestamp_ns"] <= self._age_limit(name)
                        or any(candidate[key] != metadata[key] for key in (
                            "sensor_id", "content_revision", "original_width", "original_height"))):
                    self.pending_evidence.pop(name, None)
            if not ignite and groups and any(group["boxes"] for group in groups):
                self.pending_evidence[name] = pixels, metadata, groups
            now = self.clock()
            wait = self.last_attempt.get(name, -self.interval_ns) + self.interval_ns - now
            if wait > 0 and not (ignite and (name == "thermal" or previous is None)):
                self.refresh_after_ns = min(self.refresh_after_ns or wait, wait)
            else:
                self.last_attempt[name] = now
                selected = self.pending_evidence.pop(name, (pixels, metadata, groups))
                encoded = encode_jpeg(selected[0], self.settings)
                if encoded is not None:
                    if previous is not None:
                        self.superseded[name] = previous, jpeg, now + SUPERSEDED_LEASE_NS
                    jpeg, width, height = encoded
                    previous = {**selected[1], "display_width": width, "display_height": height, "token": uuid4().hex}
                    if overlays is not None:
                        previous["overlays"] = selected[2]
                    self.images[name] = previous, jpeg
                    same = all(previous[key] == metadata[key] for key in frame_keys)
        if previous is None:
            return "unavailable", metadata
        self.tokens[name] = previous["token"]
        return ("current" if same else "cached"), previous

    def image(self, name, token, mission, decision_ns):
        if mission is None or mission != self.mission or decision_ns != self.decision_ns:
            return None
        if self.tokens.get(name) == token:
            return self.images[name][1]
        previous = self.superseded.get(name)
        if previous is not None:
            metadata, jpeg, deadline = previous
            if self.clock() >= deadline or not 0 <= decision_ns - metadata["aligned_timestamp_ns"] <= self._age_limit(name):
                self.superseded.pop(name)
            elif metadata["token"] == token:
                return jpeg
        return None
