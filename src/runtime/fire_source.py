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


class RecordedFireSource:
    """One mission clock and one owned perception stack per runtime run."""

    def __init__(self, mission, pipeline, *, provenance, max_tied_observations=32):
        if not isinstance(mission, MissionIdentity) or mission.synthetic:
            raise ValueError("Recorded fire source requires a recorded mission identity")
        if type(max_tied_observations) is not int or max_tied_observations <= 0:
            raise ValueError("Timestamp group capacity must be a positive integer")
        self.mission = mission
        self._pipeline = pipeline
        self._provenance = provenance
        self._tracker = RescueTracker(mission)
        self._max_ties = max_tied_observations
        self._pending = None
        self._current = None
        self._unknown = ()
        self._last_seconds = None
        self._pre_roll_ticks = 0
        self._eof = False

    def _read(self):
        if self._eof:
            return None
        while (item := self._pipeline.read()) is not None:
            now = item.fused.perception.timestamp_seconds
            if (isinstance(now, bool) or not isinstance(now, (int, float)) or not math.isfinite(now)
                    or (self._last_seconds is not None and now < self._last_seconds)):
                raise ValueError("Fire perception timestamps must be finite and nondecreasing")
            self._last_seconds = now
            if now < 0:
                self._pre_roll_ticks += 1
                continue
            events = events_from_fusion(item.fused, self.mission, missing=item.missing)
            return _PreparedObservation(round(now * _NS), _observation_payload(item, events), events)
        self._eof = True
        return None

    def advance(self):
        self._current = None
        self._unknown = ()
        first = self._pending if self._pending is not None else self._read()
        self._pending = None
        if first is None:
            return None
        group = [first]
        while (following := self._read()) is not None:
            if following.timestamp_ns != first.timestamp_ns:
                self._pending = following
                break
            if len(group) == self._max_ties:
                raise ValueError("Fire observation timestamp group exceeds configured capacity")
            group.append(following)
        events = tuple(event for observation in group for event in observation.events)
        self._tracker.update(first.timestamp_ns, events)
        self._unknown = tuple(event for event in events if event.information_kind is InformationKind.UNKNOWN)
        payload = {
            "schema_version": 1, "provenance": self._provenance, "pre_roll_ticks_processed": self._pre_roll_ticks,
            "observations": [observation.payload for observation in group],
            "incident_summary": {
                "events_by_information_kind": dict(Counter(event.information_kind.value for event in events)),
                **self._tracker.summary(),
            },
        }
        self._current = MissionSample(self.mission, first.timestamp_ns, payload)
        return self._current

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
        self._unknown = ()
        self._eof = True
        pipeline, self._pipeline = self._pipeline, None
        if pipeline is not None:
            pipeline.close()


def create_recorded_fire_runtime(config_path=_FIRE_CONFIG, *, perception_config_path=None,
                                 failure_config_path=None, max_tied_observations=32, **runtime_options):
    """Validate the fire configuration and open fresh production state on each start."""
    path = Path(config_path).resolve()
    config = load_config(path)
    if config["mission_type"] != "fire":
        raise ValueError("Recorded fire runtime requires a fire mission configuration")
    definition = MissionDefinition(config["mission_id"], MissionMode.RECORDED_PERCEPTION)

    def factory(mission):
        from src.perception.perception_pipeline import PerceptionPipeline

        run_config = load_config(path)
        if run_config["mission_type"] != "fire" or run_config["mission_id"] != mission.mission_id:
            raise ValueError("Fire mission configuration changed identity since runtime creation")
        injector = FailureInjector.from_file(failure_config_path) if failure_config_path is not None else None
        pipeline = build_pipeline(path)
        try:
            pipeline = PerceptionPipeline(pipeline, perception_config_path, failure_injector=injector)
            pipeline = RecoveryPipeline(pipeline)
            pipeline = FusionPipeline(pipeline)
            pipeline = MissingSensorPipeline(pipeline)
            return RecordedFireSource(mission, pipeline, provenance=run_config["provenance"],
                                      max_tied_observations=max_tied_observations)
        except BaseException:
            pipeline.close()
            raise

    return MissionRuntime(definition, factory, **runtime_options)
