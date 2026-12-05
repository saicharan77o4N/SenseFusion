"""Causal bridge from synthetic sensor deliveries to shared navigation algorithms.

No environment, trajectory truth or target geometry is consumed here. Every
scheduled LiDAR delivery (including a missing scan) advances navigation once.
"""
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from src.acquisition.gps_sensor import GpsReading, GpsSelection
from src.acquisition.imu_sensor import ImuReading
from src.acquisition.lidar_sensor import LidarScan
from src.acquisition.navigation_pipeline import NavigationObservation
from src.navigation.adaptive_navigation import AdaptiveNavigationEngine, NavigationDecision
from src.navigation.health import NavigationHealthMonitor, MonitoredNavigationObservation
from src.navigation.imu_motion import LidarImuExtrinsic, ImuMotionEstimator
from src.navigation.lidar_odometry import LidarOdometry
from .sensors import SensorDelivery, SensorMeasurement, SensorPoll

ROOT = Path(__file__).resolve().parents[2]
MODALITIES = ('gps', 'lidar', 'imu')
ORIGINS = {'gps': 'gps_antenna_body_origin', 'lidar': 'lidar_origin', 'imu': 'imu_origin'}
TYPES = {'gps': GpsReading, 'lidar': LidarScan, 'imu': ImuReading}
SOURCE = 'deterministic_simulated_measurement'
PROVENANCE = {'source': SOURCE, 'calibration': 'simulated co-located body, LiDAR, IMU and GPS origins',
              'clock': 'mission_relative_ns', 'health': 'delivery gates and shared navigation health checks'}
DENSE_LIDAR_BEAMS = (96, (-35, -25, -15, -5, 0, 5, 15, 25, 35))
DENSE_ODOMETRY = {'method': 'point_to_plane', 'voxel_size_m': .15, 'normal_radius_m': .65,
                  'min_point_to_plane_geometry_ratio': .03}


@dataclass(frozen=True)
class SimulatedNavigationResult:
    item: MonitoredNavigationObservation
    decision: NavigationDecision
    delivery_status: tuple


class SimulatedNavigation:
    """Consume complete single-timestamp polls in order, never truth snapshots.

    Default simulated sensor rates: LiDAR 10 Hz, GPS 5 Hz, IMU 100 Hz.
    IMU samples are collected over (previous LiDAR tick, current tick].
    Explicit noise/freeze/dropout is conservatively excluded, including any
    interrupted IMU batch. A missing LiDAR delivery is still a decision tick.
    """
    def __init__(self, *, monitor=None, engine=None, enable_gps_alignment=False,
                 max_imu_samples=2048, imu_assisted_icp=False, odometry_overrides=None):
        if type(max_imu_samples) is not int or not 1 <= max_imu_samples <= 16384:
            raise ValueError('Invalid IMU buffer limit')
        if type(enable_gps_alignment) is not bool:
            raise ValueError('GPS alignment must be explicitly enabled')
        self.monitor = monitor if monitor is not None else NavigationHealthMonitor(
            ROOT/'config/simulation/navigation_health_37c.json')
        if engine is None:
            # Step 37B generates all three sensors at the body origin with the
            # same axes. Do not load the unrelated recorded Ouster calibration.
            extrinsic = LidarImuExtrinsic(np.eye(4), np.eye(4), 'simulated colocated sensor axes')
            engine = AdaptiveNavigationEngine(
                odometry=LidarOdometry(overrides={'min_points': 30, **(odometry_overrides or {})}), extrinsic=extrinsic,
                imu=ImuMotionEstimator(anchor_sensor_id=self.monitor.config['sensor_ids']['imu']),
                gps_lidar_origins_compatible=enable_gps_alignment, imu_assisted_icp=imu_assisted_icp)
        self.engine = engine
        self._ids = dict(self.monitor.config['sensor_ids'])
        self._limit = max_imu_samples
        self._last = self._previous_tick = self._last_gps_used = None
        self._latest = {}
        self._imu = []
        self._imu_interrupted = self._gps_interrupted = False

    def _validate(self, poll):
        if not isinstance(poll, SensorPoll): raise ValueError('Expected a SensorPoll')
        now = poll.timestamp_ns
        if type(now) is not int or now < 0 or (self._last is not None and now <= self._last):
            raise ValueError('Simulation navigation poll time must strictly advance')
        if any(not isinstance(d, SensorDelivery) or d.decision_timestamp_ns != now for d in poll.updates):
            raise ValueError('Backlogged or invalid update; poll each scheduled timestamp')
        latest = {d.modality:d for d in poll.latest if d.modality in MODALITIES}
        updates = {d.modality:d for d in poll.updates if d.modality in MODALITIES}
        if (set(latest) != set(MODALITIES) or len(latest) != sum(d.modality in MODALITIES for d in poll.latest)
                or len(updates) != sum(d.modality in MODALITIES for d in poll.updates)):
            raise ValueError('Missing or duplicate navigation deliveries')
        for modality, d in latest.items():
            m = d.measurement
            if (not isinstance(d, SensorDelivery) or d.sensor_id != self._ids[modality]
                    or d.decision_timestamp_ns != now or d.status not in ('current','noise','frozen','unavailable')
                    or (m is None) != (d.status == 'unavailable')):
                raise ValueError('Invalid navigation delivery')
            if m is not None:
                if (not isinstance(m, SensorMeasurement) or m.modality != modality or m.sensor_id != d.sensor_id
                        or m.position_origin != ORIGINS[modality] or m.provenance != SOURCE
                        or type(m.timestamp_ns) is not int or not 0 <= m.timestamp_ns <= now
                        or m.measurement_id != f'{d.sensor_id}:{m.timestamp_ns}'
                        or m.content_revision not in ('nominal','noise') or not isinstance(m.payload,TYPES[modality])):
                    raise ValueError('Invalid simulated navigation measurement identity')
                p = m.payload
                if (p.timestamp_ns != m.timestamp_ns or p.relative_timestamp_ns != m.timestamp_ns
                        or (modality == 'gps' and (p.measurement_id != m.measurement_id or p.coordinate_frame != 'facility_z_up' or p.provenance != SOURCE))
                        or (modality == 'lidar' and (p.scan_id != m.measurement_id or p.sensor_id != d.sensor_id or p.coordinate_frame != 'os1_lidar' or p.provenance.get('source') != SOURCE or p.provenance.get('origin') != 'lidar_origin'))
                        or (modality == 'imu' and p.sensor_id != d.sensor_id)):
                    raise ValueError('Payload identity, time or coordinate convention mismatch')
            if modality in updates:
                u = updates[modality]
                if (u.sensor_id != d.sensor_id or u.status != d.status or u.measurement is not m
                        or u.is_new != d.is_new or u.restored != d.restored):
                    raise ValueError('Latest delivery does not match update')
                if d.status in ('current','noise'):
                    if not d.is_new or m.timestamp_ns != now or m.content_revision != ('nominal' if d.status == 'current' else 'noise'):
                        raise ValueError('Fresh delivery requires exact source timestamp and revision')
                elif d.is_new:
                    raise ValueError('Frozen or unavailable delivery cannot be new')
            else:
                previous = self._latest.get(modality)
                if (previous is None or previous.measurement is not m or previous.status != d.status
                        or previous.sensor_id != d.sensor_id or d.is_new or d.restored):
                    raise ValueError('Unannounced held navigation delivery change')
        return latest, updates

    def process(self, poll):
        latest, updates = self._validate(poll)
        now = poll.timestamp_ns
        self._latest, self._last = latest, now
        if 'gps' in updates and updates['gps'].status != 'current':
            self._gps_interrupted = True
        if 'imu' in updates:
            d = updates['imu']
            if d.status != 'current': self._imu_interrupted = True
            elif self._previous_tick is not None and not self._imu_interrupted:
                if len(self._imu) >= self._limit:
                    self._imu_interrupted = True
                    self._imu.clear()
                else: self._imu.append(d.measurement.payload)
        if 'lidar' not in updates: return None
        previous = self._previous_tick
        lidar = latest['lidar']
        scan = lidar.measurement.payload if lidar.status == 'current' else None
        gps = latest['gps']
        if gps.status == 'current' and not self._gps_interrupted:
            reading = gps.measurement.payload
            age = now - reading.timestamp_ns
            new = reading.timestamp_ns != self._last_gps_used
            stale = age > self.monitor.config['max_age_ns']['gps']
            selection = GpsSelection(reading, age, 'stale' if stale else 'new' if new else 'previous', new and not stale)
            if not stale: self._last_gps_used = reading.timestamp_ns
        else: selection = GpsSelection(None, None, 'unavailable', False)
        samples = tuple(self._imu) if not self._imu_interrupted and previous is not None else ()
        state = ('initializing' if previous is None and latest['imu'].status == 'current' else
                 'available' if samples else 'unavailable')
        status = tuple((m, latest[m].status) for m in MODALITIES)
        observation = NavigationObservation(scan, samples, previous, now, now, state,
            {**PROVENANCE, 'delivery_status': dict(status), 'imu_interval_interrupted': self._imu_interrupted,
             'gps_interval_interrupted': self._gps_interrupted}, selection)
        self._previous_tick = now
        self._imu.clear()
        self._imu_interrupted = self._gps_interrupted = False
        health = self.monitor.assess(observation)
        item = MonitoredNavigationObservation(observation, health)
        decision = self.engine.process(item)
        if decision.state.timestamp_ns != now:
            raise ValueError('Navigation decision timestamp mismatch')
        return SimulatedNavigationResult(item, decision, status)
