"""Compare paired navigation decisions against evaluation-only simulation truth."""
from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.navigation.imu_initialization import StationaryInitializer
from src.navigation.imu_motion import ImuMotionEstimator
from src.navigation.lidar_odometry import LidarOdometry
from src.navigation.moving_imu_initialization import MovingImuInitializer
from src.runtime import PlaybackController, create_recorded_navigation_runtime
from src.simulation import FacilityEnvironment, SimulatedSensors
from src.simulation.navigation import SimulatedNavigation, DENSE_LIDAR_BEAMS, DENSE_ODOMETRY
from src.simulation.rescue_integration import SimulatedRescueIntegration
from src.rescue import MissionIdentity

ENV = ROOT / 'config/simulation/industrial_fire_demo_37d.json'
SENSORS = ROOT / 'config/simulation/sensors_demo_37d.json'


class DiagnosticOdometry(LidarOdometry):
    def process(self, *args, **kwargs):
        self.latest = super().process(*args, **kwargs)
        return self.latest


def angle(actual, expected):
    return float(np.arccos(np.clip((np.trace(np.asarray(actual).T @ expected) - 1) / 2, -1, 1)))


def stats(rows, key):
    values = np.asarray([row[key] for row in rows])
    if not len(values):
        return {'n': 0}
    return {'n': len(values), 'rmse': float(np.sqrt(np.mean(values ** 2))), 'max': float(values.max()),
            'last': float(values[-1])}


def target_errors(truth, tick, origin, axes, sampler):
    events = {}
    for event in tick.events:
        fix = event.location
        if fix is None or fix.reference.segment != 0:
            continue
        evidence, = event.evidence
        centers = ([person.position_m for person in truth.people if person.position_m is not None]
                   if event.semantic == 'person' else
                   [(np.asarray(region.box.minimum_m) + region.box.maximum_m) * .5
                    for region in truth.regions if region.kind == 'fire' and region.value > 0])
        rotation = np.asarray(truth.drone.rotation_world_from_body)
        position = np.asarray(truth.drone.position_m)
        # Use the visible image box as the correspondence key, never the estimated
        # 3D position. Reject ambiguities instead of scoring the nearest target.
        matches = [center for center in centers
                   if (projection := sampler._projection(truth, position, rotation, center,
                                                        1.6 if event.semantic == 'person' else 1.))
                   and projection[0] == evidence.bbox_xyxy]
        if len(matches) == 1:
            expected = axes.T @ (np.asarray(matches[0]) - origin)
            events[str(evidence.detection_id)] = float(np.linalg.norm(np.asarray(fix.position_m) - expected))
    return events


def synthetic(environment, profile):
    density, options, gyro, gps = profile
    truth = FacilityEnvironment(environment)
    first = truth.snapshot().drone
    origin, axes = np.asarray(first.position_m), np.asarray(first.rotation_world_from_body)
    sampler = SimulatedSensors(FacilityEnvironment(environment), SENSORS, lidar_beams=density)
    navigation = SimulatedNavigation(imu_assisted_icp=gyro, enable_gps_alignment=gps)
    navigation.engine.odometry = odometry = DiagnosticOdometry(overrides={'min_points': 30, **options})
    stationary = StationaryInitializer(navigation.engine.extrinsic, imu_sensor_id='sim_imu', overrides={
        'accelerometer_bias_m_s2': [0., 0., 0.], 'accelerometer_bias_provenance': 'simulator nominal sensor model'})
    moving = MovingImuInitializer(navigation.engine.extrinsic, imu_sensor_id='sim_imu')
    integration = SimulatedRescueIntegration(MissionIdentity(truth.mission_id, 'evaluation', True),
                                             navigation=navigation)
    rows, diagnostics, normalized, euclidean, ratios = {}, Counter(), [], [], []
    started = perf_counter()
    while (now := sampler.next_sample_ns()) is not None:
        tick = integration.process(sampler.poll(now), cancel_return=now == 46_000_000_000)
        if tick is None:
            continue
        result = tick.navigation
        state = result.decision.state
        snapshot = truth.advance_to(now)
        actual = snapshot.drone
        row = {'has_position': state.position_m is not None, 'has_orientation': state.orientation is not None}
        expected = axes.T @ (np.asarray(actual.position_m) - origin)
        if state.position_frame == 'lidar_segment_0' and state.position_timestamp_ns == now:
            row.update(position=float(np.linalg.norm(np.asarray(state.position_m) - expected)),
                       position_uncertainty=state.position_uncertainty_m)
        if state.orientation_frame == 'lidar_segment_0' and state.orientation_timestamp_ns == now:
            row.update(orientation=angle(state.orientation, axes.T @ actual.rotation_world_from_body),
                       orientation_uncertainty=state.orientation_uncertainty_rad)
        row['targets'] = target_errors(snapshot, tick, origin, axes, sampler)
        rows[now] = row
        diagnostics.update(result.decision.reasons)
        diagnostics[f'alignment:{navigation.engine.aligner.reason}'] += 1
        diagnostics[f'odometry:{odometry.latest.status.value}:{odometry.latest.reason}'] += 1
        report = stationary.observe(result.item, odometry.latest)
        diagnostics.update(f'stationary:{v}' for v in report.reasons)
        diagnostics['stationary_ready'] += int(report.ready)
        report = moving.observe(result.item, odometry.latest)
        diagnostics.update(f'moving:{v}' for v in report.reasons)
        diagnostics['moving_ready'] += int(report.ready)
        diagnostics['translation_prediction'] += state.position_kind == 'predicted'
        if 34e9 <= now < 38e9:
            diagnostics['lost_with_return'] += tick.status['gps_status'] == 'lost_after_healthy' and tick.status['return_requested']
        if 42e9 <= now < 44e9:
            diagnostics['total_outage_abstention'] += not row['has_position'] and not row['has_orientation']
        reg = odometry.latest.registration
        if reg and reg.status == 'accepted':
            euclidean.append(reg.inlier_rmse_m)
            if reg.normal_rmse_m is not None:
                normalized.append(reg.normal_rmse_m)
                ratios.append(reg.normal_geometry_ratio)
    return rows, dict(diagnostics), dict(wall_seconds=perf_counter() - started,
        euclidean_residual_median=float(np.median(euclidean)) if euclidean else None,
        normal_residual_median=float(np.median(normalized)) if normalized else None,
        min_normal_geometry_ratio=min(ratios, default=None))


def compare(arms):
    shared = {}
    for key in ('position', 'orientation'):
        shared[key] = set.intersection(*(set(t for t, r in rows.items() if key in r) for rows, _, _ in arms.values()))
    shared_targets = set.intersection(*(set((t, detection) for t, r in rows.items() for detection in r['targets'])
                                       for rows, _, _ in arms.values()))
    results = {}
    for name, (rows, diagnostics, timing) in arms.items():
        report = dict(diagnostics=diagnostics, timing=timing, ticks=len(rows))
        for key in shared:
            eligible = [r for r in rows.values() if key in r]
            report[key] = dict(full=stats(eligible, key), shared=stats([rows[t] for t in sorted(shared[key])], key),
                availability=sum(r[f'has_{key}'] for r in rows.values()),
                within_heuristic_bound=sum(r[key] <= r[f'{key}_uncertainty'] for r in eligible))
        for kind in ('person', 'fire'):
            full = [{'error': error} for r in rows.values() for detection, error in r['targets'].items() if kind in detection]
            paired = [{'error': rows[t]['targets'][detection]} for t, detection in shared_targets if kind in detection]
            report[kind] = dict(full=stats(full, 'error'), shared=stats(paired, 'error'))
        results[name] = report
    return results


def recorded():
    results = {}
    for name in ('newer_college_01', 'newer_college_extended_12_23'):
        player = PlaybackController(create_recorded_navigation_runtime(ROOT / 'config/missions' / f'{name}.json'), speed=None)
        player.start()
        counts, samples = Counter(), []
        try:
            while True:
                before = perf_counter()
                snapshot = player.poll()['runtime']
                samples.append((perf_counter() - before) * 1000)
                tick = snapshot['current']
                if tick is None:
                    if snapshot['state'] != 'completed':
                        raise RuntimeError(snapshot['errors'])
                    break
                counts['ticks'] += 1
                state = tick['navigation']['state']
                counts['position'] += state['position_m'] is not None
                counts['orientation'] += state['orientation'] is not None
                counts['continuity_breaks'] += not state['continuity']
                counts[tick['gps_status']] += 1
        finally:
            player.stop()
        results[name] = dict(counts, p95_ms=float(np.percentile(samples[:-1], 95)))
    return results


def imu_holdout():
    """Acquire a stationary anchor, then withhold all LiDAR from the standalone predictor."""
    sampler = SimulatedSensors(FacilityEnvironment(ENV), SENSORS, lidar_beams=DENSE_LIDAR_BEAMS)
    truth = FacilityEnvironment(ENV)
    first = truth.snapshot().drone
    axes, origin = np.asarray(first.rotation_world_from_body), np.asarray(first.position_m)
    nav = SimulatedNavigation()
    nav.engine.odometry = odometry = DiagnosticOdometry(overrides={'min_points': 30, **DENSE_ODOMETRY})
    stationary = StationaryInitializer(nav.engine.extrinsic, imu_sensor_id='sim_imu', overrides={
        'accelerometer_bias_m_s2': [0., 0., 0.], 'accelerometer_bias_provenance': 'simulator nominal sensor model'})
    estimator = ImuMotionEstimator(anchor_sensor_id='sim_imu')
    anchor = None
    rows = []
    while (now := sampler.next_sample_ns()) is not None:
        result = nav.process(sampler.poll(now))
        if result is None:
            continue
        if anchor is None:
            report = stationary.observe(result.item, odometry.latest)
            if report.ready and report.segment == 0:
                stationary.initialize_estimator(estimator, report)
                anchor = now
            continue
        state = estimator.consume(result.item).state
        actual = truth.advance_to(now).drone
        reference = axes.T @ (np.asarray(actual.position_m) - origin)
        rows.append(dict(horizon_ms=(now - anchor) / 1e6, status=state.status.value,
                         error_m=None if state.position_m is None else float(np.linalg.norm(state.position_m - reference)),
                         error_rad=None if state.rotation_world_from_imu is None else
                         angle(state.rotation_world_from_imu, axes.T @ actual.rotation_world_from_body)))
        if state.position_m is None:
            break
    return dict(anchor_ns=anchor, predictions=rows)


if __name__ == '__main__':
    baseline = (None, {}, False, False)
    candidate = (DENSE_LIDAR_BEAMS, DENSE_ODOMETRY, False, False)
    result = {'imu_holdout': imu_holdout(), 'recorded_unchanged_defaults': recorded()}
    with TemporaryDirectory(dir=ROOT / 'outputs') as temp:
        for seed in (None, 2027):
            evaluated = ENV
            if seed is not None:
                evaluated = Path(temp) / 'environment.json'
                config = json.loads(ENV.read_text(encoding='utf-8'))
                config['seed'] = seed
                evaluated.write_text(json.dumps(config), encoding='utf-8')
            profiles = {'baseline': baseline, 'candidate': candidate}
            if seed is None:
                profiles.update({'sparse_gyro': (None, {}, True, False),
                                 'dense_identity': (DENSE_LIDAR_BEAMS, {}, False, False),
                                 'candidate_gyro': (*candidate[:2], True, False),
                                 'candidate_gps': (*candidate[:2], False, True)})
            result[str(seed or 'original_seed')] = compare({name: synthetic(evaluated, profile)
                                                           for name, profile in profiles.items()})
            print(seed or 'original seed', flush=True)
    destination = ROOT / 'outputs/navigation_40.json'
    destination.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    print(destination)
