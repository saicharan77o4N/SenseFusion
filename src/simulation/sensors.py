"""Causal synthetic evidence generation. No truth objects enter sensor payloads."""

from dataclasses import dataclass
from fractions import Fraction
import json
import math
from pathlib import Path

import numpy as np

from src.acquisition.failure_injection import FailureMode
from src.acquisition.gps_sensor import GpsReading
from src.acquisition.imu_sensor import ImuReading
from src.acquisition.lidar_sensor import LidarScan
from src.acquisition.numeric_sensor import SensorReading
from src.perception.detection import Detection, DetectionResult

from .environment import FacilityEnvironment, _number


NS = 1_000_000_000
_CONFIG = Path(__file__).resolve().parents[2] / "config/simulation/sensors_37b.json"
MODALITIES = ("rgb", "thermal", "audio", "gas", "temperature", "gps", "lidar", "imu")
_SOURCE = "deterministic_simulated_measurement"


@dataclass(frozen=True)
class ThermalCue:
    bbox_xyxy: tuple
    apparent_temperature_c: float


@dataclass(frozen=True)
class AcousticCue:
    category: str
    relative_level: float


@dataclass(frozen=True)
class OpticalRangeCue:
    """Simulated co-located optical range/bearing measurement; no world coordinates."""
    measurement_id: str
    detection_id: str
    semantic: str
    bbox_xyxy: tuple
    timestamp_ns: int
    body_vector_m: tuple
    uncertainty_m: float
    provenance: str = "simulated_optical_range_bearing_proxy"


@dataclass(frozen=True)
class SensorMeasurement:
    modality: str
    sensor_id: str
    measurement_id: str
    timestamp_ns: int
    content_revision: str
    payload: object
    provenance: str = _SOURCE
    position_origin: str | None = None
    target_ranges: tuple[OpticalRangeCue, ...] = ()


@dataclass(frozen=True)
class SensorDelivery:
    modality: str
    sensor_id: str
    decision_timestamp_ns: int
    status: str
    measurement: SensorMeasurement | None
    is_new: bool
    restored: bool = False


@dataclass(frozen=True)
class SensorPoll:
    timestamp_ns: int
    updates: tuple[SensorDelivery, ...]
    latest: tuple[SensorDelivery, ...]


@dataclass(frozen=True)
class _Sensor:
    sensor_id: str
    rate: Fraction
    noise: float

    def timestamp(self, index):
        return index * NS * self.rate.denominator // self.rate.numerator


def _center(box):
    return tuple((a + b)/2 for a, b in zip(box.minimum_m, box.maximum_m))


class SimulatedSensors:
    """Own the truth clock and emit each configured sample at most once."""

    def __init__(self, environment=None, config_path=_CONFIG, *, max_poll_updates=2048, lidar_beams=None,
                 scheduled_faults=True):
        self._environment = environment if environment is not None else FacilityEnvironment()
        self.duration_ns = self._environment.duration_ns
        if self._environment.snapshot().timestamp_ns != 0:
            raise ValueError("Sensor simulation requires a fresh environment clock")
        path = Path(config_path)
        if path.stat().st_size > 128 * 1024:
            raise ValueError("Sensor configuration exceeds its byte budget")
        config = json.loads(path.read_text(encoding="utf-8"))
        if lidar_beams is not None:
            azimuth_count, elevations = lidar_beams
            config["lidar"].update(azimuth_count=azimuth_count, elevation_deg=list(elevations))
        try:
            self._load(config)
        except (KeyError, TypeError, OverflowError) as exc:
            raise ValueError("Invalid simulation sensor configuration") from exc
        if not scheduled_faults:
            self._failures = {modality: [] for modality in MODALITIES}
        if type(max_poll_updates) is not int or not 8 <= max_poll_updates <= 16_384:
            raise ValueError("Invalid poll update budget")
        self._max_updates = max_poll_updates
        self._indexes = dict.fromkeys(MODALITIES, 0)
        self._latest = {}
        self._last_good = {}
        self._modes = {}
        self._operator_disabled = frozenset()
        self._drop_pending = set()
        self._now = -1

    def set_operator_overrides(self, disabled):
        newly_disabled = disabled - self._operator_disabled
        self._drop_pending.update(newly_disabled)
        self._drop_pending.intersection_update(disabled)
        for modality in newly_disabled:
            self._last_good.pop(modality, None)
        self._operator_disabled = disabled

    def _scheduled_mode(self, modality, stamp):
        return next((m for start, end, m in self._failures[modality] if start <= stamp < end), None)

    def scheduled_failures(self, timestamp_ns):
        return {m: mode.value for m in MODALITIES if (mode := self._scheduled_mode(m, timestamp_ns))}

    def _load(self, config):
        if type(config["schema_version"]) is not int or config["schema_version"] != 1 or set(config["sensors"]) != set(MODALITIES):
            raise ValueError("Expected version 1 settings for all eight modalities")
        self._sensors = {}
        ids = set()
        for modality in MODALITIES:
            item = config["sensors"][modality]
            sensor_id, rate, noise = item["id"], item["rate_hz"], item["noise_std"]
            if (not isinstance(sensor_id, str) or not sensor_id.strip() or sensor_id in ids
                    or not _number(rate) or not .01 <= rate <= 250
                    or not _number(noise) or not 0 <= noise <= 10):
                raise ValueError(f"Invalid identity, rate or noise for {modality}")
            ids.add(sensor_id)
            self._sensors[modality] = _Sensor(sensor_id, Fraction(str(rate)), noise)
        optics = config["optics"]
        fovs = optics["horizontal_fov_deg"], optics["vertical_fov_deg"]
        if not all(_number(v) and 0 < v < 180 for v in fovs):
            raise ValueError("Invalid optical field of view")
        self._fov_tangents = tuple(math.tan(math.radians(v)/2) for v in fovs)
        self._optical_range, self._audio_range = optics["range_m"], optics["audio_range_m"]
        lidar = config["lidar"]
        self._lidar_range = lidar["range_m"]
        if not all(_number(v) and 0 < v <= 100 for v in (self._optical_range, self._audio_range, self._lidar_range)):
            raise ValueError("Invalid sensor range")
        count, elevations = lidar["azimuth_count"], lidar["elevation_deg"]
        if (type(count) is not int or not 4 <= count <= 360
                or not isinstance(elevations, list) or not 1 <= len(elevations) <= 32
                or count * len(elevations) > 2048
                or not all(_number(v) and -90 <= v <= 90 for v in elevations)
                or len(set(elevations)) != len(elevations)):
            raise ValueError("Invalid LiDAR beam configuration")
        self._directions = np.array([
            (math.cos(e)*math.cos(a), math.cos(e)*math.sin(a), math.sin(e))
            for e in map(math.radians, elevations)
            for a in (math.tau*i/count for i in range(count))
        ])
        self._failures = {modality: [] for modality in MODALITIES}
        failures = config["failures"]
        if not isinstance(failures, list) or len(failures) > 128:
            raise ValueError("Failure schedule exceeds its record budget")
        for item in failures:
            modality, mode = item["modality"], FailureMode(item["mode"])
            start, end = item["start_ns"], item["end_ns"]
            if (mode not in (FailureMode.UNAVAILABLE, FailureMode.BLACKOUT, FailureMode.NOISE, FailureMode.FROZEN)
                    or mode is FailureMode.BLACKOUT and modality not in ("rgb", "thermal")
                    or type(start) is not int or type(end) is not int or not 0 <= start < end <= self.duration_ns + 1):
                raise ValueError("Invalid simulated failure interval")
            self._failures[modality].append((start, end, mode))
        for intervals in self._failures.values():
            intervals.sort(key=lambda item: item[0])
            if any(left[1] > right[0] for left, right in zip(intervals, intervals[1:])):
                raise ValueError("Failure intervals cannot overlap for a sensor")

    def next_sample_ns(self):
        stamp = min(self._sensors[m].timestamp(self._indexes[m]) for m in MODALITIES)
        return stamp if stamp <= self.duration_ns else None

    def next_lidar_sample_ns(self):
        """Read the next scheduled LiDAR delivery time, including dropouts."""
        stamp = self._sensors['lidar'].timestamp(self._indexes['lidar'])
        return stamp if stamp <= self.duration_ns else None

    def poll(self, timestamp_ns):
        if type(timestamp_ns) is not int or not max(0, self._now) <= timestamp_ns <= self.duration_ns:
            raise ValueError("Poll must use a causal integer timestamp inside the mission")
        # floor(i*NS/rate) <= t exactly when i < (t+1)*rate/NS.
        due = 0
        for m, sensor in self._sensors.items():
            upper = Fraction(timestamp_ns + 1, NS) * sensor.rate
            due += max(0, math.ceil(upper) - self._indexes[m])
        if due > self._max_updates:
            raise ValueError("Poll update budget exceeded; advance in smaller intervals")
        updates = []
        updated_modalities = set()
        while (stamp := self.next_sample_ns()) is not None and stamp <= timestamp_ns:
            truth = self._environment.advance_to(stamp)
            lidar_due = bool(self._drop_pending) and self.next_lidar_sample_ns() == stamp
            for modality, sensor in self._sensors.items():
                index = self._indexes[modality]
                if sensor.timestamp(index) == stamp:
                    delivery = self._sample(modality, sensor, index, truth)
                    self._indexes[modality] += 1
                elif modality in self._drop_pending and (lidar_due or modality in ("gps", "imu")):
                    # Invalidate held evidence immediately at the relevant bridge
                    # boundary without moving the next physical sample time.
                    self._modes[modality] = FailureMode.UNAVAILABLE
                    delivery = SensorDelivery(modality, sensor.sensor_id, stamp, "unavailable", None, False)
                else:
                    continue
                self._drop_pending.discard(modality)
                updates.append(delivery)
                updated_modalities.add(modality)
                self._latest[modality] = delivery
        self._now = timestamp_ns
        latest = tuple(SensorDelivery(
            m, self._sensors[m].sensor_id, timestamp_ns, d.status, d.measurement,
            d.is_new and m in updated_modalities, d.restored and m in updated_modalities,
        ) for m, d in self._latest.items())
        return SensorPoll(timestamp_ns, tuple(updates), latest)

    def _sample(self, modality, sensor, index, truth):
        stamp = truth.timestamp_ns
        mode = (FailureMode.UNAVAILABLE if modality in self._operator_disabled
                else self._scheduled_mode(modality, stamp))
        restored = self._modes.get(modality) is not None and mode is None
        self._modes[modality] = mode
        if mode is FailureMode.UNAVAILABLE:
            return SensorDelivery(modality, sensor.sensor_id, stamp, "unavailable", None, False)
        if mode is FailureMode.FROZEN:
            held = self._last_good.get(modality)
            status = "frozen" if held is not None else "unavailable"
            return SensorDelivery(modality, sensor.sensor_id, stamp, status, held, False)
        rng = self._environment.random_stream(index * len(MODALITIES) + MODALITIES.index(modality))
        noise = sensor.noise * (5 if mode is FailureMode.NOISE else 1)
        identity = f"{sensor.sensor_id}:{stamp}"
        revision = mode.value if mode is not None else "nominal"
        target_ranges = []
        if mode is FailureMode.BLACKOUT:
            payload = DetectionResult("unavailable") if modality == "rgb" else ()
        else:
            payload = self._measure(modality, truth, sensor, identity, noise, rng,
                                    target_ranges=target_ranges if modality == "rgb" and mode is None else None,
                                    range_rng=self._environment.random_stream(2**31 + index) if modality == "rgb" and mode is None else None)
        measurement = SensorMeasurement(
            modality, sensor.sensor_id, identity, stamp, revision, payload,
            position_origin={"gps": "gps_antenna_body_origin", "lidar": "lidar_origin",
                             "imu": "imu_origin"}.get(modality),
            target_ranges=tuple(target_ranges),
        )
        if mode is not FailureMode.BLACKOUT:
            self._last_good[modality] = measurement
        return SensorDelivery(modality, sensor.sensor_id, stamp, mode.value if mode else "current",
                              measurement, True, restored)

    def _projection(self, truth, position, rotation, target, size):
        delta = np.asarray(target) - position
        distance = math.hypot(*delta)
        if not 0 < distance <= self._optical_range:
            return None
        x, y, z = rotation.T @ delta
        if x <= 0:
            return None
        fx, fy = self._fov_tangents
        u, v = .5 - y/(2*x*fx), .5 - z/(2*x*fy)
        if not 0 <= u <= 1 or not 0 <= v <= 1 or not truth.line_of_sight(position, target):
            return None
        half_u, half_v = size/(4*x*fx), size/(4*x*fy)
        return (float(max(0., u-half_u)), float(max(0., v-half_v)),
                float(min(1., u+half_u)), float(min(1., v+half_v))), distance

    def _measure(self, modality, truth, sensor, identity, noise, rng, *, target_ranges=None, range_rng=None):
        drone = truth.drone
        position = np.asarray(drone.position_m)
        rotation = np.asarray(drone.rotation_world_from_body)
        stamp, sensor_id = truth.timestamp_ns, sensor.sensor_id
        seconds = stamp / NS
        if modality == "rgb":
            targets = [(0, "person", p.position_m, 1.6) for p in truth.people if p.position_m is not None]
            for region in truth.regions:
                if region.kind == "fire" and region.value > 0:
                    center = _center(region.box)
                    targets.append((1, "fire", center, 1.))
                    if region.value >= .55:
                        targets.append((2, "smoke", center, 1.4))
            detections = []
            indexes = {"sim_rgb_person": 0, "sim_rgb_fire": 0}
            for class_id, label, target, size in targets:
                projection = self._projection(truth, position, rotation, target, size)
                if projection is not None:
                    box, distance = projection
                    score = float(np.clip(1-distance/(2*self._optical_range)+rng.normal(0, noise), 0., 1.))
                    detections.append(Detection(class_id, label, score, box, sensor_id, seconds,
                                                {"source": _SOURCE, "model": "geometric_visibility_proxy",
                                                 "coordinates": "normalized_image"}))
                    detector = "sim_rgb_person" if label == "person" else "sim_rgb_fire"
                    detection_id = f"{detector}:{indexes[detector]}"
                    indexes[detector] += 1
                    if target_ranges is not None and label in ("person", "fire"):
                        # Independent bounded proxy error; do not export target IDs,
                        # exact world position, hidden geometry or hazard boundaries.
                        vector = rotation.T @ (np.asarray(target) - position)
                        vector = vector + range_rng.uniform(-.02, .02, 3)
                        if vector[0] > 0:
                            target_ranges.append(OpticalRangeCue(
                                f"{identity}:range:{detection_id}", detection_id, label, box,
                                stamp, tuple(float(v) for v in vector), .05))
            return DetectionResult("success", tuple(detections))
        if modality == "thermal":
            cues = []
            for region in truth.regions:
                if region.kind == "temperature" and region.value > 24:
                    projection = self._projection(truth, position, rotation, _center(region.box), 1.)
                    if projection is not None:
                        box, distance = projection
                        apparent = 24 + (region.value-24)/(1 + distance/self._optical_range)
                        cues.append(ThermalCue(box, apparent + float(rng.normal(0, noise))))
            return tuple(cues)
        if modality == "audio":
            sources = [("distress", p.position_m, 1.) for p in truth.people
                       if p.position_m is not None and p.state == "distressed"]
            sources.extend(("fire_crackle", _center(r.box), r.value)
                           for r in truth.regions if r.kind == "fire" and r.value > 0)
            cues = []
            for category, target, level in sources:
                distance = math.dist(position, target)
                if distance <= self._audio_range:
                    transmission = 1. if truth.line_of_sight(position, target) else .2
                    heard = level*transmission/(1 + distance) + float(rng.normal(0, noise))
                    if heard >= .07:
                        cues.append(AcousticCue(category, min(heard, 1.)))
            return tuple(cues)
        if modality in ("gas", "temperature"):
            regions = truth.regions_at(position)
            if modality == "gas":
                base = max((r.value for r in regions if r.kind == "gas"), default=0.)
                values = {"co_ppm": max(0., base + float(rng.normal(0, noise))),
                          "h2s_ppm": 0., "oxygen_percent": 20.9}
            else:
                base = max((r.value for r in regions if r.kind == "temperature"), default=24.)
                values = {"temperature_c": base + float(rng.normal(0, noise))}
            return SensorReading(sensor_id, seconds, values, {"source": _SOURCE, "model": "local_point_sample"})
        if modality == "gps":
            measured = position + rng.normal(0, noise, 3)
            return GpsReading(identity, stamp, stamp, tuple(measured.tolist()), noise, noise, "facility_z_up",
                              _SOURCE, float(sensor.rate), self._environment.seed)
        if modality == "imu":
            specific_force = rotation.T @ (np.asarray(drone.acceleration_world_m_s2) - (0., 0., -9.80665))
            gyro = np.asarray(drone.angular_velocity_body_rad_s) + rng.normal(0, noise, 3)
            acceleration = specific_force + rng.normal(0, noise, 3)
            return ImuReading(stamp, stamp, tuple(gyro.tolist()), tuple(acceleration.tolist()), sensor_id)
        ranges = []
        for direction in self._directions:
            hit = truth.raycast(position, rotation @ direction, self._lidar_range)
            if hit is None or hit.distance_m == 0:
                continue
            distance = min(hit.distance_m, hit.distance_m + float(rng.normal(0, noise)))
            if distance > 0:
                ranges.append(direction * distance)
        points = np.asarray(ranges, dtype=float).reshape(-1, 3)
        # Immutable byte storage also prevents a consumer re-enabling writes.
        points = np.frombuffer(points.tobytes(), dtype=float).reshape(-1, 3)
        return LidarScan(sensor_id, identity, stamp, stamp, "os1_lidar", points, len(points), 0, 0,
                         tuple(points.min(axis=0)) if len(points) else None,
                         tuple(points.max(axis=0)) if len(points) else None,
                         {"source": _SOURCE, "model": "first_return_raycast", "origin": "lidar_origin"})
