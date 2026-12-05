"""Recorded fire perception source for the cooperative mission runtime."""

from collections import Counter
from dataclasses import asdict, dataclass
import math
from pathlib import Path

from src.acquisition.failure_injection import FailureInjector
from src.acquisition.mission_config import load_config
from src.acquisition.mission_loader import build_pipeline
from src.fusion import FusionPipeline, MissingSensorPipeline
from src.rescue import InformationKind, MissionIdentity, RescueTracker, events_from_fusion, prioritize_incidents
from src.sensor_health import RecoveryPipeline

from .mission_runtime import MissionDefinition, MissionMode, MissionRuntime, MissionSample, validate_report_identity
from src.startup import report_startup


_FIRE_CONFIG = Path(__file__).resolve().parents[2] / "config/missions/fire_scene_01.json"
_NS = 1_000_000_000


def _component_details(name, evidence):
    """Project known detector results without masks, frames or audio buffers."""
    if evidence is None:
        return {}
    if name in ("person", "fire"):
        return {"detections": [asdict(detection) for detection in evidence.detections]}
    if name == "thermal":
        return {"candidates": [asdict(candidate) for candidate in evidence.candidates],
                "evidence_sensor_id": evidence.sensor_id, "evidence_timestamp_seconds": evidence.timestamp_seconds,
                "method": evidence.method, "provenance": evidence.provenance,
                "limitations": evidence.limitations}
    if name in ("environment_gas", "environment_temperature"):
        return {"metrics": {metric: asdict(value) for metric, value in evidence.items()}}
    if name == "acoustic":
        return {"matches": [asdict(match) for match in evidence.matches], "limitations": evidence.limitations}
    if name in ("yamnet", "ast"):
        return {"predictions": [asdict(prediction) for prediction in evidence.predictions],
                "model_sha256": evidence.model_sha256, "provenance": evidence.provenance,
                "uncertainty": evidence.uncertainty, "latency_ms": evidence.latency_ms}
    if name == "speech":
        return {"possible_distress": evidence.possible_distress, "model_sha256": evidence.model_sha256,
                "segments": [asdict(segment) for segment in evidence.segments],
                "provenance": evidence.provenance}
    return {}


def _observation_payload(item, events):
    perception = item.fused.perception
    components = {}
    for name, component in perception.components.items():
        components[name] = {
            "status": component.status, "source_timestamp_seconds": component.source_timestamp_seconds,
            "source_start_timestamp_seconds": component.source_start_timestamp_seconds,
            "measurement_id": component.measurement_id, "content_revision": component.content_revision,
            "age_seconds": component.age_seconds, "error": component.error,
            **_component_details(name, component.evidence),
        }
    video = perception.mission.environment.video
    health = None if perception.health is None else asdict(perception.health)
    if health is not None:
        for sensor in health["observations"]:
            age = sensor["measurement_age_seconds"]
            if age is not None and not math.isfinite(age):
                sensor["measurement_age_seconds"] = None
    reliability = perception.reliability
    recovery = perception.recovery
    return {
        "decision_timestamp_seconds": perception.timestamp_seconds,
        "frames": {
            name: None if frame is None else {
                "sensor_id": frame.sensor_id, "frame_index": frame.frame_index,
                "source_timestamp_seconds": frame.timestamp_seconds,
                "content_revision": frame.content_revision, "provenance": getattr(frame, "provenance", {}),
            }
            for name, frame in video.frames.items()
        },
        "health": health,
        "reliability": None if reliability is None else asdict(reliability),
        "recovery": None if recovery is None else asdict(recovery),
        "perception": components,
        "perception_limitations": perception.limitations,
        "fusion": asdict(item.fused.fusion),
        "missing": asdict(item.missing),
        "rescue_events": [event.to_dict() for event in events],
    }


@dataclass(frozen=True)
class _PreparedObservation:
    timestamp_ns: int
    payload: dict
    events: tuple
    video_frames: tuple


class RecordedFireSource:
    """One mission clock and one owned perception stack per runtime run."""

    def __init__(self, mission, pipeline, *, provenance, max_tied_observations=32,
                 include_video=False, thermal_offset=0.0, synchronization_status="disabled",
                 perception=None, controllable_sensors=(), duration_ns=None):
        if not isinstance(mission, MissionIdentity) or mission.synthetic:
            raise ValueError("Recorded fire source requires a recorded mission identity")
        if type(max_tied_observations) is not int or max_tied_observations <= 0:
            raise ValueError("Timestamp group capacity must be a positive integer")
        self.mission = mission
        self._pipeline = pipeline
        self._perception = perception
        self.controllable_sensors = controllable_sensors
        self.duration_ns = duration_ns
        self._operator_overrides = None
        self._provenance = provenance
        self._tracker = RescueTracker(mission)
        self._max_ties = max_tied_observations
        self._pending = None
        self._current = None
        self._unknown = ()
        self._last_seconds = None
        self._pre_roll_ticks = 0
        self._eof = False
        self._include_video = include_video
        self._thermal_offset = thermal_offset
        self._synchronization_status = synchronization_status
        self._video_frames = ()

    def set_operator_overrides(self, disabled):
        self._operator_overrides = disabled

    def scheduled_failures(self, relative_ns):
        injector = None if self._perception is None else self._perception.failure_injector
        return {} if injector is None else injector.scheduled_failures(self._last_seconds)

    def _read(self):
        if self._eof:
            return None
        while True:
            if self._operator_overrides is not None:
                boundary = self._perception.peek_decision_seconds()
                if boundary is not None and boundary >= 0:
                    if self._perception.failure_injector is None:
                        self._perception.failure_injector = FailureInjector()
                    self._perception.failure_injector.set_operator_overrides(self._operator_overrides, boundary)
                    self._operator_overrides = None
            item = self._pipeline.read()
            if item is None:
                break
            now = item.fused.perception.timestamp_seconds
            if (isinstance(now, bool) or not isinstance(now, (int, float)) or not math.isfinite(now)
                    or (self._last_seconds is not None and now < self._last_seconds)):
                raise ValueError("Fire perception timestamps must be finite and nondecreasing")
            self._last_seconds = now
            if now < 0:
                self._pre_roll_ticks += 1
                continue
            events = events_from_fusion(item.fused, self.mission, missing=item.missing)
            frames = ()
            if self._include_video:
                video = item.fused.perception.mission.environment.video
                frames = tuple((name, frame, round((frame.timestamp_seconds + offset) * _NS))
                               for name, offset in (("rgb", 0.), ("thermal", self._thermal_offset))
                               if (frame := video.frames.get(name)) is not None)
            return _PreparedObservation(round(now * _NS), _observation_payload(item, events), events, frames)
        self._eof = True
        return None

    def advance(self):
        self._current = None
        self._video_frames = ()
        self._unknown = ()
        latest = self._pending if self._pending is not None else self._read()
        self._pending = None
        if latest is None:
            return None
        timestamp_ns = latest.timestamp_ns
        observations = [latest.payload]
        events = list(latest.events)
        while True:
            if self._perception is not None:
                next_time = self._perception.peek_decision_seconds()
                if next_time is not None and round(next_time * _NS) != timestamp_ns:
                    break
            following = self._read()
            if following is None:
                break
            if following.timestamp_ns != timestamp_ns:
                self._pending = following
                break
            if len(observations) == self._max_ties:
                raise ValueError("Fire observation timestamp group exceeds configured capacity")
            observations.append(following.payload)
            events.extend(following.events)
            latest = following
        self._tracker.update(timestamp_ns, events)
        self._unknown = tuple(event for event in events if event.information_kind is InformationKind.UNKNOWN)
        payload = {
            "schema_version": 1, "provenance": self._provenance, "pre_roll_ticks_processed": self._pre_roll_ticks,
            "observations": observations,
            "incident_summary": {
                "events_by_information_kind": dict(Counter(event.information_kind.value for event in events)),
                **self._tracker.summary(),
            },
        }
        self._current = MissionSample(self.mission, timestamp_ns, payload)
        # The last member of a tie is authoritative, including absent frames.
        self._video_frames = latest.video_frames
        return self._current

    def video_frames(self, sample):
        return self._video_frames if sample is self._current else ()

    def recording_alignment(self):
        if self._include_video:
            return {"thermal_offset_seconds": self._thermal_offset,
                    "synchronization_status": self._synchronization_status}
        return None

    def assess(self, sample):
        if sample is not self._current or sample is None:
            raise ValueError("Fire assessment requires the exact current sample")
        snapshot = self._tracker.snapshot()
        validate_report_identity(snapshot, mission=sample.mission, timestamp_ns=sample.timestamp_ns)
        report = prioritize_incidents(snapshot, sample.timestamp_ns, unknown_events=self._unknown)
        report.update(assessment_status="current_tick_only", rescue_snapshot=snapshot,
                      provenance=self._provenance)
        validate_report_identity(report, mission=sample.mission, timestamp_ns=sample.timestamp_ns)
        return MissionSample(self.mission, sample.timestamp_ns, report)

    def close(self):
        self._current = self._pending = None
        self._video_frames = ()
        self._unknown = ()
        self._eof = True
        self._operator_overrides = None
        self._perception = None
        pipeline, self._pipeline = self._pipeline, None
        if pipeline is not None:
            pipeline.close()


def create_recorded_fire_runtime(config_path=_FIRE_CONFIG, *, perception_config_path=None,
                                 failure_config_path=None, max_tied_observations=32, include_video=False,
                                 firewatch_backend="opencv_cpu", **runtime_options):
    """Validate the fire configuration and open fresh production state on each start."""
    path = Path(config_path).resolve()
    config = load_config(path)
    if config["mission_type"] != "fire":
        raise ValueError("Recorded fire runtime requires a fire mission configuration")
    definition = MissionDefinition(config["mission_id"], MissionMode.RECORDED_PERCEPTION)

    def factory(mission):
        report_startup("Loading perception libraries")
        from src.perception.perception_pipeline import PerceptionPipeline

        run_config = load_config(path)
        if run_config["mission_type"] != "fire" or run_config["mission_id"] != mission.mission_id:
            raise ValueError("Fire mission configuration changed identity since runtime creation")
        injector = FailureInjector.from_file(failure_config_path) if failure_config_path is not None else None
        report_startup("Opening recordings and checking synchronization")
        pipeline = build_pipeline(path)
        try:
            report_startup("Initializing perception detectors")
            if firewatch_backend == "opencv_cpu":
                pipeline = PerceptionPipeline(pipeline, perception_config_path, failure_injector=injector)
            else:
                pipeline = PerceptionPipeline(pipeline, perception_config_path, failure_injector=injector,
                                              firewatch_backend=firewatch_backend)
            environment = getattr(pipeline.mission, "environment_pipeline", None) if include_video else None
            video = getattr(environment, "video_pipeline", None)
            thermal_offset = getattr(video, "applied_offset", 0.0)
            duration = getattr(video, "duration_seconds", None)
            perception = pipeline
            pipeline = RecoveryPipeline(pipeline)
            pipeline = FusionPipeline(pipeline)
            pipeline = MissingSensorPipeline(pipeline)
            report_startup("Preparing recovery, fusion and incident tracking")
            return RecordedFireSource(mission, pipeline, provenance=run_config["provenance"],
                                      max_tied_observations=max_tied_observations, include_video=include_video,
                                      thermal_offset=thermal_offset,
                                      synchronization_status=getattr(video, "synchronization_status", "disabled"),
                                      perception=perception,
                                      duration_ns=None if duration is None else round(duration * _NS),
                                      controllable_sensors=tuple(run_config.get("paths", {}).keys() &
                                                                 {"rgb", "thermal", "gas", "temperature", "audio"}))
        except BaseException:
            pipeline.close()
            raise

    return MissionRuntime(definition, factory, **runtime_options)
