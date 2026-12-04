"""Bounded scripted facility ground truth at the current mission time."""

from bisect import bisect_right
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path

import numpy as np


_NS = 1_000_000_000
_DEFAULT = Path(__file__).resolve().parents[2] / "config/simulation/industrial_fire_37a.json"


def _number(value):
    return type(value) in (float, int) and math.isfinite(value)


def _vector(value):
    if isinstance(value, np.ndarray):
        value = value.tolist()
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("Expected a finite three-vector")
    result = tuple(value)
    if not all(_number(x) for x in result):
        raise ValueError("Expected a finite three-vector")
    return result


def _time(value, end):
    if type(value) is not int or not 0 <= value <= end:
        raise ValueError("Timestamp must be integer nanoseconds within the mission")
    return value


@dataclass(frozen=True)
class Box:
    minimum_m: tuple
    maximum_m: tuple

    @classmethod
    def parse(cls, value):
        low, high = map(_vector, value)
        if any(a >= b for a, b in zip(low, high)):
            raise ValueError("Box dimensions must be positive")
        return cls(low, high)

    def contains(self, point):
        return all(a <= x <= b for a, x, b in zip(self.minimum_m, point, self.maximum_m))

    def overlaps_volume(self, other):
        return all(max(a, c) < min(b, d) for a, b, c, d in zip(
            self.minimum_m, self.maximum_m, other.minimum_m, other.maximum_m))

    def intersection(self, origin, direction, limit):
        """First parameter on the closed segment/ray using slab clipping."""
        enter, leave = 0., limit
        for low, high, point, delta in zip(self.minimum_m, self.maximum_m, origin, direction):
            if delta == 0:
                if not low <= point <= high:
                    return None
                continue
            a, b = sorted(((low - point) / delta, (high - point) / delta))
            enter, leave = max(enter, a), min(leave, b)
            if enter > leave:
                return None
        return enter


@dataclass(frozen=True)
class Obstacle:
    id: str
    kind: str
    box: Box


@dataclass(frozen=True)
class RegionState:
    id: str
    kind: str
    box: Box
    value: float
    units: str


@dataclass(frozen=True)
class PersonState:
    id: str
    position_m: tuple | None
    state: str


@dataclass(frozen=True)
class DroneState:
    position_m: tuple
    rotation_world_from_body: tuple
    velocity_world_m_s: tuple
    acceleration_world_m_s2: tuple
    angular_velocity_body_rad_s: tuple


@dataclass(frozen=True)
class RayHit:
    obstacle_id: str
    distance_m: float
    position_m: tuple


@dataclass(frozen=True)
class GroundTruthFrame:
    mission_id: str
    timestamp_ns: int
    bounds: Box
    drone: DroneState
    obstacles: tuple[Obstacle, ...]
    openings: tuple[Obstacle, ...]
    regions: tuple[RegionState, ...]
    people: tuple[PersonState, ...]

    def occupied(self, position_m):
        point = _vector(position_m)
        return any(obstacle.box.contains(point) for obstacle in self.obstacles)

    def raycast(self, origin_m, direction, max_distance_m):
        origin, direction = _vector(origin_m), _vector(direction)
        norm = math.hypot(*direction)
        if norm == 0 or not math.isfinite(norm) or not _number(max_distance_m) or max_distance_m < 0:
            raise ValueError("Expected a nonzero direction and finite nonnegative range")
        unit = tuple(v / norm for v in direction)
        hits = []
        for obstacle in self.obstacles:
            distance = obstacle.box.intersection(origin, unit, max_distance_m)
            if distance is not None:
                hits.append((distance, obstacle.id))
        if not hits:
            return None
        distance, identity = min(hits)
        return RayHit(identity, distance, tuple(a + distance * v for a, v in zip(origin, unit)))

    def line_of_sight(self, start_m, end_m):
        start, end = _vector(start_m), _vector(end_m)
        delta = tuple(b - a for a, b in zip(start, end))
        return all(obstacle.box.intersection(start, delta, 1.) is None for obstacle in self.obstacles)

    def regions_at(self, position_m):
        point = _vector(position_m)
        return tuple(region for region in self.regions if region.value > 0 and region.box.contains(point))

    def to_dict(self):
        return {"schema_version": 1, "provenance": "simulation_ground_truth",
                "coordinate_frame": "facility_z_up", **asdict(self)}


def _schedule(rows, end, valid):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 128:
        raise ValueError("Schedule requires 1 to 128 entries")
    stamps, values = zip(*rows)
    stamps = tuple(_time(t, end) for t in stamps)
    if stamps[0] != 0 or any(a >= b for a, b in zip(stamps, stamps[1:])) or not all(map(valid, values)):
        raise ValueError("Schedule must begin at zero and contain ordered times and valid values")
    return stamps, values


def _current(schedule, timestamp):
    stamps, values = schedule
    return values[bisect_right(stamps, timestamp) - 1]


def _blend(u):
    return u**3 * (10 + u * (-15 + 6*u))


@dataclass(frozen=True)
class _Knot:
    timestamp_ns: int
    position_m: tuple
    yaw_rad: float


class FacilityEnvironment:
    """Forward-only mission clock. Only current ground-truth frames are published."""

    def __init__(self, config_path=_DEFAULT):
        path = Path(config_path)
        if path.stat().st_size > 256 * 1024:
            raise ValueError("Facility configuration exceeds the byte budget")
        config = json.loads(path.read_text(encoding="utf-8"))
        try:
            self._load(config)
        except (KeyError, TypeError, OverflowError) as exc:
            raise ValueError("Invalid industrial mission configuration") from exc
        self._now_ns = 0

    def _load(self, config):
        self.duration_ns = config["duration_ns"]
        self.seed = config["seed"]
        self.mission_id = config["mission_id"]
        if (type(config["schema_version"]) is not int or config["schema_version"] != 1
                or type(self.duration_ns) is not int or not 0 < self.duration_ns <= 3600 * _NS
                or type(self.seed) is not int or not 0 <= self.seed < 2**32
                or not isinstance(self.mission_id, str) or not self.mission_id.strip()):
            raise ValueError("Invalid facility version, mission, duration or seed")
        self.bounds = Box.parse(config["bounds_m"])
        ids = set()

        def records(key):
            rows = config[key]
            if not isinstance(rows, list) or not 1 <= len(rows) <= 128:
                raise ValueError(f"{key} requires 1 to 128 records")
            for row in rows:
                identity = row["id"]
                if not isinstance(identity, str) or not identity.strip() or identity in ids:
                    raise ValueError("Facility record IDs must be nonempty and unique")
                ids.add(identity)
                yield row

        def box(row):
            value = Box.parse(row["bounds_m"])
            if not self.bounds.contains(value.minimum_m) or not self.bounds.contains(value.maximum_m):
                raise ValueError("Facility geometry must fit inside facility bounds")
            return value

        self._obstacles = []
        for row in records("obstacles"):
            if row["kind"] not in ("wall", "machinery", "debris"):
                raise ValueError("Unknown obstacle kind")
            start = _time(row.get("start_ns", 0), self.duration_ns)
            end = row.get("end_ns")
            if end is not None and _time(end, self.duration_ns) <= start:
                raise ValueError("Obstacle active interval must be ordered")
            self._obstacles.append((Obstacle(row["id"], row["kind"], box(row)), start, end))
        self._openings = tuple(Obstacle(row["id"], row["kind"], box(row)) for row in records("openings"))
        if {opening.kind for opening in self._openings} != {"entrance", "exit"} or any(
            opening.box.overlaps_volume(o.box) for opening in self._openings
            for o, start, _ in self._obstacles if start == 0
        ):
            raise ValueError("Facility requires initially unobstructed entrance and exit geometry")
        for opening in self._openings:
            if not any(opening.box.minimum_m[axis] == self.bounds.minimum_m[axis]
                       or opening.box.maximum_m[axis] == self.bounds.maximum_m[axis] for axis in (0, 1)):
                raise ValueError("An entrance or exit must reach the facility perimeter")
        units = {"fire": "relative_intensity", "gas": "ppm", "temperature": "degC"}
        self._regions = []
        for row in records("regions"):
            kind = row["kind"]
            cap = 1. if kind == "fire" else 1000.
            schedule = _schedule(row["schedule"], self.duration_ns, lambda x: _number(x) and 0 <= x <= cap)
            self._regions.append((row["id"], kind, box(row), units[kind], schedule))
        if {row[1] for row in self._regions} != set(units):
            raise ValueError("Facility requires fire, gas and temperature regions")
        self._people = []
        for row in records("people"):
            point = _vector(row["position_m"])
            if not self.bounds.contains(point) or any(o.box.contains(point) for o, _, _ in self._obstacles):
                raise ValueError("Person location intersects an obstacle or lies outside the facility")
            schedule = _schedule(row["schedule"], self.duration_ns,
                                 lambda x: x in ("sheltering", "distressed", "evacuated"))
            self._people.append((row["id"], point, schedule))

        trajectory = config["trajectory"]
        if not isinstance(trajectory, list) or not 2 <= len(trajectory) <= 128:
            raise ValueError("Trajectory requires 2 to 128 knots")
        knots = tuple(_Knot(_time(row["timestamp_ns"], self.duration_ns),
                            _vector(row["position_m"]), self._yaw(row["yaw_rad"])) for row in trajectory)
        if knots[0].timestamp_ns != 0 or knots[-1].timestamp_ns != self.duration_ns:
            raise ValueError("Trajectory must span the mission clock")
        if any(not self.bounds.contains(knot.position_m) for knot in knots):
            raise ValueError("Trajectory lies outside the facility")
        limits = tuple(config["motion_limits"][key] for key in ("speed_m_s", "acceleration_m_s2", "yaw_rate_rad_s"))
        if not all(_number(value) and value > 0 for value in limits):
            raise ValueError("Motion limits must be finite and positive")
        for a, b in zip(knots, knots[1:]):
            self._validate_leg(a, b, limits)
        self._knots = knots
        self._times = tuple(k.timestamp_ns for k in knots)

    @staticmethod
    def _yaw(value):
        if not _number(value) or abs(value) > 2 * math.pi:
            raise ValueError("Expected bounded yaw in radians")
        return value

    @staticmethod
    def _turn(a, b):
        return math.remainder(b.yaw_rad - a.yaw_rad, 2 * math.pi)

    def _validate_leg(self, a, b, limits):
        ns = b.timestamp_ns - a.timestamp_ns
        if ns <= 0:
            raise ValueError("Trajectory timestamps must strictly increase")
        duration = ns / _NS
        delta = np.asarray(b.position_m) - a.position_m
        distance = math.dist(a.position_m, b.position_m)
        peaks = (1.875 * distance / duration, (10 / math.sqrt(3)) * distance / duration**2,
                 1.875 * abs(self._turn(a, b)) / duration)
        if any(peak > limit for peak, limit in zip(peaks, limits)):
            raise ValueError("Trajectory exceeds configured motion limits")
        for obstacle, start, end in self._obstacles:
            lo = max(a.timestamp_ns, start)
            hi = b.timestamp_ns if end is None else min(b.timestamp_ns, end)
            if lo > hi or lo == end:
                continue
            p = np.asarray(a.position_m) + _blend((lo - a.timestamp_ns) / ns) * delta
            q = np.asarray(a.position_m) + _blend((hi - a.timestamp_ns) / ns) * delta
            # The monotone blend traverses the entire straight centerline.
            if obstacle.box.intersection(p, q - p, 1.) is not None:
                raise ValueError(f"Trajectory intersects active obstacle {obstacle.id}")

    def advance_to(self, timestamp_ns):
        timestamp_ns = _time(timestamp_ns, self.duration_ns)
        if timestamp_ns < self._now_ns:
            raise ValueError("Mission clock cannot move backward")
        self._now_ns = timestamp_ns
        return self.snapshot()

    def random_stream(self, stream_id):
        """Recreate a deterministic independent stream for downstream simulation."""
        if type(stream_id) is not int or not 0 <= stream_id < 2**32:
            raise ValueError("Random stream ID must be an unsigned 32-bit integer")
        return np.random.default_rng(np.random.SeedSequence([self.seed, stream_id]))

    def _drone(self, now):
        index = min(bisect_right(self._times, now) - 1, len(self._knots) - 2)
        a, b = self._knots[index:index+2]
        ns = b.timestamp_ns - a.timestamp_ns
        seconds = ns / _NS
        u = (now - a.timestamp_ns) / ns
        weight = _blend(u)
        rate = 30 * u**2 * (1 - u)**2 / seconds
        accel = 60 * u * (1 - u) * (1 - 2*u) / seconds**2
        delta = tuple(y - x for x, y in zip(a.position_m, b.position_m))
        turn = self._turn(a, b)
        yaw = a.yaw_rad + weight * turn
        c, s = math.cos(yaw), math.sin(yaw)
        return DroneState(tuple(p + weight * d for p, d in zip(a.position_m, delta)),
                          ((c, -s, 0.), (s, c, 0.), (0., 0., 1.)),
                          tuple(rate * d for d in delta), tuple(accel * d for d in delta),
                          (0., 0., turn * rate))

    def snapshot(self):
        now = self._now_ns
        regions = []
        for identity, kind, box, units, schedule in self._regions:
            value = _current(schedule, now)
            if value > 0:
                regions.append(RegionState(identity, kind, box, value, units))
        people = []
        for identity, position, schedule in self._people:
            state = _current(schedule, now)
            people.append(PersonState(identity, None if state == "evacuated" else position, state))
        return GroundTruthFrame(
            self.mission_id, now, self.bounds, self._drone(now),
            tuple(o for o, start, end in self._obstacles if start <= now and (end is None or now < end)),
            self._openings, tuple(regions), tuple(people),
        )
