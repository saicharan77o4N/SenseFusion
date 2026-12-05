"""Recorded Newer College navigation source for the cooperative runtime."""

from dataclasses import asdict
from pathlib import Path
import numpy as np

from src.acquisition.mission_config import load_config
from src.acquisition.mission_loader import build_pipeline
from src.navigation import AdaptiveNavigationEngine, NavigationFailureInjector, NavigationHealthPipeline
from src.navigation.route_validator import LidarEvidence, LocalizedSensorPose, _published_lidar_pose
from src.rescue import MissionIdentity, SpatialReference
from src.rescue.mission_navigation import MissionNavigation
from src.sensor_health import Eligibility

from .mission_runtime import MissionDefinition, MissionMode, MissionRuntime, MissionSample, validate_report_identity


_NAVIGATION_CONFIG = Path(__file__).resolve().parents[2] / "config/missions/newer_college_01.json"


def _current_evidence(item, decision):
    scan = item.observation.lidar
    state = decision.state
    if scan is None or scan.timestamp_ns != state.timestamp_ns:
        return None
    identity = state.position_frame, state.position_origin, state.segment
    transform = _published_lidar_pose(decision, state.timestamp_ns, identity)
    if transform is None:
        return None
    pose = LocalizedSensorPose(
        state.timestamp_ns, state.position_frame, state.segment, state.position_origin, transform,
        state.position_uncertainty_m, state.orientation_uncertainty_rad, True, "published adaptive navigation pose",
    )
    return LidarEvidence(scan.scan_id, scan, item.health, pose)


def _display_ray_space(ray_space, mission, limit):
    if ray_space is None:
        return None
    result = {**ray_space, "mission": asdict(mission), "display_cell_limit_per_kind": limit}
    truncated = False
    for key in ("hit_cells", "ray_supported_cells"):
        cells = ray_space[key]
        count = len(cells)
        result[f"{key}_count"] = count
        if count > limit:
            result[key] = [cells[index * count // limit] for index in range(limit)]
            truncated = True
    result["display_truncated"] = truncated
    return result


def _display_scan(item, decision, limit):
    """Sample a current eligible cloud for presentation only."""
    if not limit:
        return None
    scan = item.observation.lidar
    state = decision.state
    if scan is None or scan.timestamp_ns != state.timestamp_ns or item.health.timestamp_ns != state.timestamp_ns:
        return None
    rows = [row for row in item.health.sensors if row.modality == 'lidar'
            and row.sensor_id == scan.sensor_id and row.decision_timestamp_ns == scan.timestamp_ns
            and row.measurement_timestamp_ns == scan.timestamp_ns]
    if (len(rows) != 1 or rows[0].reliability.eligibility != Eligibility.ELIGIBLE
            or not rows[0].reliability.effective_score):
        return None
    points = scan.xyz
    eligible = np.flatnonzero(np.isfinite(points).all(axis=1) & np.any(points != 0., axis=1))
    count = min(len(eligible), limit)
    if not count:
        return None
    sample = points[eligible[np.arange(count) * len(eligible) // count]]
    identity = state.position_frame, state.position_origin, state.segment
    pose = _published_lidar_pose(decision, state.timestamp_ns, identity)
    if pose is None:
        reference = dict(frame=scan.coordinate_frame, origin='lidar_origin', segment=None)
    else:
        sample = sample @ pose[:3, :3].T + pose[:3, 3]
        reference = dict(frame=identity[0], origin=identity[1], segment=identity[2])
    return dict(reference=reference, sensor_local=pose is None, timestamp_ns=scan.timestamp_ns,
                sensor_id=scan.sensor_id, scan_id=scan.scan_id, total=len(points),
                points=np.round(sample, 3).tolist())


def _check_return_timestamps(report, now):
    alternative = report["alternative"] or {}
    for route in (report["original_route"], alternative.get("candidate")):
        if route is not None and route["decision_timestamp_ns"] != now:
            raise ValueError("Return candidate timestamp mismatch")
    validations = [alternative.get("original_validation"), alternative.get("candidate_validation")]
    validations.extend(impact["validation"] for impact in (report["original_impact"], report["alternative_impact"])
                       if impact is not None)
    if any(validation is not None and validation["timestamp_ns"] != now for validation in validations):
        raise ValueError("Route validation timestamp mismatch")


class RecordedNavigationSource:
    """Own one monitored navigation stream, engine and controller per run."""

    def __init__(self, mission, pipeline, engine, controller, *, gps_configured, provenance,
                 display_cell_limit=512, display_scan_limit=0):
        if not isinstance(mission, MissionIdentity) or mission.synthetic or controller.mission != mission:
            raise ValueError("Recorded navigation source requires a matching recorded mission identity")
        if type(gps_configured) is not bool or type(display_cell_limit) is not int or display_cell_limit <= 0:
            raise ValueError("Invalid navigation source configuration")
        self.mission = mission
        self._pipeline = pipeline
        self._engine = engine
        self._controller = controller
        self._gps_configured = gps_configured
        self._provenance = provenance
        self._display_cell_limit = display_cell_limit
        self._display_scan_limit = display_scan_limit
        self._origin_ns = None
        self._last_ns = None
        self._current = self._current_item = self._decision = None
        self.pending_return_control = None
        self.controllable_sensors = ('lidar', 'imu', 'gps') if gps_configured else ('lidar', 'imu')
        self._operator_overrides = None

    def set_operator_overrides(self, disabled):
        self._operator_overrides = disabled

    def scheduled_failures(self, relative_ns):
        injector = getattr(self._pipeline, 'injector', None)
        return {} if injector is None else injector.scheduled_failures(relative_ns)

    def advance(self):
        self._current = self._current_item = self._decision = None
        if self._pipeline is None:
            return None
        item = (self._pipeline.read() if self._operator_overrides is None else
                self._pipeline.read(operator_overrides=self._operator_overrides))
        if item is None:
            return None
        self._operator_overrides = None
        observation = item.observation
        now, relative = observation.timestamp_ns, observation.relative_timestamp_ns
        if (type(now) is not int or type(relative) is not int or not 0 <= relative <= now
                or (self._last_ns is not None and now <= self._last_ns)):
            raise ValueError("Recorded navigation timestamps must be strictly increasing integer nanoseconds")
        origin = now - relative
        if self._origin_ns is not None and origin != self._origin_ns:
            raise ValueError("Recorded navigation relative clock changed origin")
        if item.health.timestamp_ns != now or item.health.relative_timestamp_ns != relative:
            raise ValueError("Navigation health timestamp mismatch")

        decision = self._engine.process(item)
        if decision.state.timestamp_ns != now:
            raise ValueError("Adaptive navigation decision timestamp mismatch")
        status = self._controller.advance(
            self.mission, decision, health=item.health,
            manual_return=self.pending_return_control == "request",
            cancel_return=self.pending_return_control == "cancel",
        )
        validate_report_identity(status, mission=self.mission, timestamp_ns=now)
        reference = SpatialReference.from_navigation(self.mission, decision)
        scan = observation.lidar
        payload = {
            **status, "relative_timestamp_ns": relative, "gps_configured": self._gps_configured,
            "mission_provenance": self._provenance,
            "health": asdict(item.health),
            "navigation": {
                "state": asdict(decision.state), "mode": decision.mode.value,
                "active_sources": decision.active_sources, "reliability": dict(decision.reliability),
                "reasons": decision.reasons, "provenance": decision.provenance,
            },
            "spatial_reference": None if reference is None else asdict(reference),
            "scan": None if scan is None else {
                "scan_id": scan.scan_id, "timestamp_ns": scan.timestamp_ns, "coordinate_frame": scan.coordinate_frame,
                "point_count": scan.point_count,
            },
            "failure_injection": asdict(self._pipeline.injection_state) if self._pipeline.injection_state else None,
        }
        self.pending_return_control = None
        self._origin_ns, self._last_ns = origin, now
        self._current = MissionSample(self.mission, now, payload)
        self._current_item, self._decision = item, decision
        return self._current

    def assess(self, sample):
        if sample is None or sample is not self._current:
            raise ValueError("Navigation assessment requires the exact current sample")
        if self.pending_return_control is not None:
            raise RuntimeError("Advance navigation to apply the pending return control")
        report = self._controller.assess(
            self.mission, self._decision, primary_lidar=_current_evidence(self._current_item, self._decision),
            include_ray_space=True,
        )
        validate_report_identity(report, mission=sample.mission, timestamp_ns=sample.timestamp_ns)
        _check_return_timestamps(report, sample.timestamp_ns)
        for field in ("rescue_snapshot", "priority"):
            validate_report_identity(report[field], mission=sample.mission, timestamp_ns=sample.timestamp_ns)
        ray_space = report["ray_space"]
        if ray_space is not None and ray_space["timestamp_ns"] != sample.timestamp_ns:
            raise ValueError("Ray-space assessment timestamp mismatch")
        reference = SpatialReference.from_navigation(self.mission, self._decision)
        if report["spatial_reference"] != (None if reference is None else asdict(reference)):
            raise ValueError("Navigation assessment spatial reference mismatch")
        if ray_space is not None and ray_space["available"] and (
            reference is None or (ray_space["coordinate_frame"], ray_space["position_origin"], ray_space["segment"])
            != (reference.coordinate_frame, reference.position_origin, reference.segment)
        ):
            raise ValueError("Ray-space assessment spatial reference mismatch")
        payload = {
            **report, "relative_timestamp_ns": self._current_item.observation.relative_timestamp_ns,
            "gps_configured": self._gps_configured, "mission_provenance": self._provenance,
            "ray_space": _display_ray_space(ray_space, sample.mission, self._display_cell_limit),
        }
        if self._display_scan_limit:
            payload['display_scan'] = _display_scan(self._current_item, self._decision, self._display_scan_limit)
        return MissionSample(sample.mission, sample.timestamp_ns, payload)

    def close(self):
        self._current = self._current_item = self._decision = None
        self.pending_return_control = None
        pipeline, self._pipeline = self._pipeline, None
        if pipeline is not None:
            pipeline.close()


class RecordedNavigationRuntime(MissionRuntime):
    """Expose navigation return controls without expanding the generic runtime API."""

    @property
    def _pending_return_control(self):
        return None if self._source is None else self._source.pending_return_control

    @property
    def assessment_due(self):
        return self._pending_return_control is None and super().assessment_due

    def _queue_return_control(self, control):
        if self.state not in self._ACTIVE:
            raise RuntimeError("Return control requires a running or paused navigation mission")
        self._source.pending_return_control = control
        return self.snapshot()

    def request_return(self):
        return self._queue_return_control("request")

    def cancel_return(self):
        return self._queue_return_control("cancel")

    def assess(self):
        if self._pending_return_control is not None:
            raise RuntimeError("Advance navigation to apply the pending return control")
        return super().assess()

    def snapshot(self):
        return {**super().snapshot(), "pending_return_control": self._pending_return_control}


def create_recorded_navigation_runtime(config_path=_NAVIGATION_CONFIG, *, failure_intervals=(),
                                       display_cell_limit=512, display_scan_limit=0, **runtime_options):
    """Configure a recorded navigation run without changing estimator defaults."""
    path = Path(config_path).resolve()
    config = load_config(path)
    if config["mission_type"] != "navigation":
        raise ValueError("Recorded navigation runtime requires a navigation mission configuration")
    if type(display_cell_limit) is not int or display_cell_limit <= 0:
        raise ValueError("Display cell limit must be a positive integer")
    if type(display_scan_limit) is not int or not 0 <= display_scan_limit <= 2048:
        raise ValueError("Invalid display scan limit")
    definition = MissionDefinition(config["mission_id"], MissionMode.RECORDED_NAVIGATION)
    intervals = tuple(failure_intervals)

    def factory(mission):
        run_config = load_config(path)
        if run_config["mission_type"] != "navigation" or run_config["mission_id"] != mission.mission_id:
            raise ValueError("Navigation mission configuration changed identity since runtime creation")
        injector = NavigationFailureInjector(intervals)
        engine = AdaptiveNavigationEngine()
        controller = MissionNavigation(mission, mission_start_confirmed=False)
        pipeline = NavigationHealthPipeline(build_pipeline(path), injector=injector)
        return RecordedNavigationSource(
            mission, pipeline, engine, controller, gps_configured="gps" in run_config["paths"],
            provenance=run_config["provenance"], display_cell_limit=display_cell_limit,
            display_scan_limit=display_scan_limit,
        )

    return RecordedNavigationRuntime(definition, factory, **runtime_options)
