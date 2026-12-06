"""Footage-aligned simulator plant and explicitly labeled reference journey."""

import json
from math import comb
from pathlib import Path

import numpy as np

from src.acquisition.failure_injection import FailureMode
from src.acquisition.ignite import DURATION_NS, NS
from src.simulation import FacilityEnvironment, SimulatedSensors
from src.simulation.environment import DroneState, _blend


STEP_NS = NS // 10
EMERGENCY_INPUTS = ('rgb', 'thermal', 'gps')
RETURN_RAMP_SECONDS = 1.5


def _bezier(controls, t):
    degree = len(controls) - 1
    weights = np.column_stack([comb(degree, i) * t**i * (1 - t)**(degree - i) for i in range(degree + 1)])
    return weights @ controls


class IgniteEnvironment(FacilityEnvironment):
    def __init__(self, config_path):
        self.profile = json.loads(Path(config_path).with_name('ignite_motion_43.json').read_text(encoding='utf-8'))
        self._maneuver = None
        self.reference_return = False
        super().__init__(config_path)

    def _load(self, config):
        trajectory = config['reference_waypoints']
        config['trajectory'] = trajectory + [{**trajectory[-1], 'timestamp_ns': config['duration_ns']}]
        super()._load(config)
        self.seconds = np.array([row['timestamp_ns'] / NS for row in trajectory])
        self.positions = np.array([row['position_m'] for row in trajectory], dtype=float)
        slopes = np.diff(self.positions, axis=0) / np.diff(self.seconds)[:, None]
        self.tangents = np.zeros_like(self.positions)
        a, b = slopes[:-1], slopes[1:]
        np.divide(2 * a * b, a + b, out=self.tangents[1:-1], where=(a * b > 0))
        self.reference_speed = float(config['reference_return_speed_m_s'])
        self.outbound_samples = np.array([self.interpolate(t)[0] for t in np.linspace(0, 75, 751)])
        self._build_reference_return()

    def _build_reference_return(self):
        end, start = self.positions[-1], self.positions[0]
        turn = end + np.array([(0, 0, 0), (1.8, 1.8, 0), (3.6, 3.6, 0), (-5, 10, 0),
                               (-4, 1, 0), (-4, -2, 0)])
        join = turn[-1]
        # Match the turn's tangent and curvature where it joins the approach.
        tangent = join - turn[-2]
        bend = join - 2 * turn[-2] + turn[-3]
        approach = np.array([join, join + tangent, join + 2 * tangent + bend,
                             start + (10, 17, 0), start + (2.3, 6, 0), start])
        segments = [(turn, np.linspace(0, 1, 301)), (approach, np.linspace(0, 1, 701)[1:])]
        self.return_samples = np.vstack([_bezier(points, t) for points, t in segments])
        first = np.vstack([_bezier(5 * np.diff(points, axis=0), t) for points, t in segments])
        second = np.vstack([_bezier(20 * np.diff(points, n=2, axis=0), t) for points, t in segments])
        self.return_headings = np.unwrap(np.arctan2(first[:, 1], first[:, 0]))
        self.return_curvatures = (first[:, 0] * second[:, 1] - first[:, 1] * second[:, 0]) / np.linalg.norm(first, axis=1)**3
        steps = np.linalg.norm(np.diff(self.return_samples, axis=0), axis=1)
        self.distances = np.r_[0., np.cumsum(steps)]
        self.length = float(self.distances[-1])
        self.return_seconds = self.length / self.reference_speed + RETURN_RAMP_SECONDS
        self.reference_duration_ns = DURATION_NS + int(np.ceil(self.return_seconds * NS / STEP_NS)) * STEP_NS

    def interpolate(self, seconds):
        i = int(np.clip(np.searchsorted(self.seconds, seconds, side='right') - 1, 0, len(self.seconds) - 2))
        h = self.seconds[i + 1] - self.seconds[i]
        u = (seconds - self.seconds[i]) / h
        p = self.positions[i]
        d = self.positions[i + 1] - p
        m, n = h * self.tangents[i:i+2]
        a, b = m + n - 2 * d, 3 * d - 2 * m - n
        return p + u * (m + u * (b + u * a)), (m + u * (2 * b + 3 * u * a)) / h, (2 * b + 6 * u * a) / h**2

    def reference_state(self, now):
        traveled, _, _ = self._reference_progress(now)
        position = tuple(float(np.interp(traveled, self.distances, self.return_samples[:, axis])) for axis in range(3))
        return position, self.length - traveled

    def _reference_progress(self, now):
        elapsed = min(self.return_seconds, max(0., (now - DURATION_NS) / NS))
        remaining = self.return_seconds - elapsed
        ramp = RETURN_RAMP_SECONDS
        speed = self.reference_speed
        if elapsed >= ramp and remaining >= ramp:
            return speed * (elapsed - ramp / 2), speed, 0.
        u = min(elapsed, remaining) / ramp
        distance = speed * ramp * u**3 * (1 - .5 * u)
        velocity = speed * u**2 * (3 - 2 * u)
        acceleration = 6 * speed * u * (1 - u) / ramp
        return (distance, velocity, acceleration) if elapsed < ramp else (self.length - distance, velocity, -acceleration)

    def reference_heading(self, now):
        traveled, _, _ = self._reference_progress(now)
        yaw = float(np.interp(traveled, self.distances, self.return_headings))
        return float(np.cos(yaw)), float(np.sin(yaw)), 0.

    def command_body_step(self, movement):
        if self._now_ns < DURATION_NS or np.linalg.norm(movement) > .100001:
            raise ValueError('Unexpected virtual return movement')
        drone = self._drone(self._now_ns)
        delta = np.asarray(drone.rotation_world_from_body) @ movement
        endpoint = np.asarray(drone.position_m) + delta
        # The plant can refuse a move. Only subsequent measurements report its position.
        distance = float(np.linalg.norm(delta))
        if not self.bounds.contains(endpoint) or (distance and self.snapshot().raycast(drone.position_m, delta, distance) is not None):
            delta = np.zeros(3)
        self._maneuver = self._now_ns, drone, delta

    def _drone(self, now):
        if self._maneuver is None or now < self._maneuver[0]:
            if self.reference_return and now >= DURATION_NS:
                position, _ = self.reference_state(now)
                traveled, speed, tangential = self._reference_progress(now)
                c, s, _ = self.reference_heading(now)
                yaw_rate = speed * float(np.interp(traveled, self.distances, self.return_curvatures))
                return DroneState(position, ((c, -s, 0.), (s, c, 0.), (0., 0., 1.)),
                                  (speed * c, speed * s, 0.),
                                  (tangential * c - speed * yaw_rate * s, tangential * s + speed * yaw_rate * c, 0.),
                                  (0., 0., yaw_rate))
            seconds = min(75., now / NS)
            position, velocity, acceleration = self.interpolate(seconds)
            heading = velocity if np.any(velocity) else (self.positions[1] - self.positions[0] if now == 0 else self.positions[-1] - self.positions[-2])
            yaw = np.arctan2(heading[1], heading[0])
            c, s = float(np.cos(yaw)), float(np.sin(yaw))
            planar = heading[0] ** 2 + heading[1] ** 2
            rate = (heading[0] * acceleration[1] - heading[1] * acceleration[0]) / planar if planar else 0.
            return DroneState(tuple(position), ((c, -s, 0.), (s, c, 0.), (0., 0., 1.)),
                              tuple(velocity), tuple(acceleration), (0., 0., float(rate)))
        start, drone, delta = self._maneuver
        interval = STEP_NS / NS
        u = min(1., (now - start) / STEP_NS)
        rate = 30 * u**2 * (1 - u)**2 / interval
        accel = 60 * u * (1 - u) * (1 - 2*u) / interval**2
        return DroneState(tuple(np.asarray(drone.position_m) + _blend(u) * delta), drone.rotation_world_from_body,
                          tuple(delta * rate), tuple(delta * accel), (0., 0., 0.))


class IgniteSensors(SimulatedSensors):
    @property
    def reference_environment(self):
        return self._environment

    def _scheduled_mode(self, modality, stamp):
        if stamp >= DURATION_NS and modality in EMERGENCY_INPUTS:
            return FailureMode.UNAVAILABLE
        return super()._scheduled_mode(modality, stamp)

    def command_body_step(self, movement):
        self._environment.command_body_step(movement)

    def motion_status(self, timestamp):
        if timestamp >= DURATION_NS:
            return None
        row = self._environment.profile[min(len(self._environment.profile) - 1, timestamp // 600_000_000)]
        return dict(state=row['motion'], inlier_fraction=row['inlier_fraction'])
