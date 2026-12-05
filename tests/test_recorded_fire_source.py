from dataclasses import replace
import json
import unittest
from unittest.mock import patch

import numpy as np

from src.acquisition.failure_injection import FailureInjector, FailureInterval, FailureMode
from src.acquisition.environment_pipeline import EnvironmentPipeline
from src.acquisition.mission_pipeline import MissionPipeline
from src.acquisition.replay_engine import ReplayEngine
from src.fusion import (
    Evidence, EvidenceContribution, EvidencePolarity, FusedAssessment, FusedObservation, FusionReport,
    InferenceObservation, MissingSensorObservation, MissingSensorReport, ReconstructionObservation,
    ReconstructionSource,
)
from src.perception.detection import Detection, DetectionResult
from src.perception.perception_pipeline import ComponentResult, PerceptionObservation, PerceptionPipeline
from src.perception.thermal_detector import ThermalEvidence
from src.rescue import InformationKind, MissionIdentity
from src.runtime import (MissionDefinition, MissionMode, MissionRuntime, PlaybackController,
                         RecordedFireSource, create_recorded_fire_runtime)
from tests.test_failure_injection import mission as fire_input


class Sequence:
    def __init__(self, values=(), *, close_error=None):
        self.values = iter(values)
        self.close_error = close_error
        self.reads = 0
        self.closes = 0

    def read(self):
        self.reads += 1
        value = next(self.values, None)
        if isinstance(value, BaseException):
            raise value
        return value

    def close(self):
        self.closes += 1
        if self.close_error is not None:
            raise self.close_error


def observation(now, frame_index, *, stamp=None, cached=False, include_inference=False):
    stamp = now if stamp is None else stamp
    env = fire_input(now)
    env.environment.video.frames["rgb"].frame_index = frame_index
    fire = Evidence("fire", "rgb", "rgb", "fire", stamp, .8, EvidencePolarity.POSITIVE,
                    f"rgb:{frame_index}", semantic="fire", detection_id=str(frame_index),
                    bbox_xyxy=(frame_index * 20., 0., frame_index * 20. + 5., 5.))
    contribution = EvidenceContribution(fire, now - stamp, .8, .7, 1., "success", True, cached, .45, ())
    assessments = (FusedAssessment("fire", .45, .5, ("uncalibrated_support",), (), (contribution,), (), ()),
                   FusedAssessment("thermal_hazard", None, 0., (), (), (), (), ()))
    thermal = ThermalEvidence("success", mask=np.zeros((32, 32), dtype=np.uint8))
    p = PerceptionObservation(now, env, {"thermal": ComponentResult("success", evidence=thermal)})
    inferences = reconstructions = ()
    if include_inference:
        inferences = (InferenceObservation("thermal_hazard", InformationKind.INFERRED, now, .3, "test_rule",
                                           (fire,), ("fixture",), ("uncalibrated",)),)
        source = ReconstructionSource("gas", stamp, 1., {"source": "fixture"}, .8)
        reconstructions = (ReconstructionObservation(
            "co_ppm", InformationKind.INFERRED, now, 1., "ppm", "persistence", (stamp,), "gas",
            {}, (.5, 1.5), (), .4, (source,)),)
    return MissingSensorObservation(FusedObservation(p, FusionReport(now, assessments)),
                                    MissingSensorReport(now, inferences, reconstructions))


class RecordedFireSourceTests(unittest.TestCase):
    def runtime(self, items, **source_options):
        pipeline = Sequence(items)
        definition = MissionDefinition("fire_scene_01", MissionMode.RECORDED_PERCEPTION)
        runtime = MissionRuntime(definition, lambda mission: RecordedFireSource(
            mission, pipeline, provenance="fixture recorded fire", **source_options))
        runtime.start()
        self.addCleanup(runtime.stop)
        return runtime, pipeline

    def test_same_time_and_rounded_ties_preserve_distinct_evidence(self):
        runtime, pipeline = self.runtime([
            observation(1., 1), observation(1., 2), observation(1.0000000002, 3), observation(2., 4),
        ])
        tick = runtime.poll()
        self.assertEqual((tick["processed_ticks"], tick["last_timestamp_ns"], pipeline.reads),
                         (1, 1_000_000_000, 4))
        observations = tick["current"]["observations"]
        self.assertEqual([item["frames"]["rgb"]["frame_index"] for item in observations], [1, 2, 3])
        self.assertEqual(observations[-1]["decision_timestamp_seconds"], 1.0000000002)
        self.assertEqual(tick["current"]["incident_summary"]["events_by_information_kind"]["observed"], 3)
        report = runtime.assess()["data"]
        self.assertEqual(report["timestamp_ns"], tick["last_timestamp_ns"])
        self.assertEqual(report["mission"], tick["mission"])
        self.assertEqual(len(report["rescue_snapshot"]["incidents"]), 3)
        self.assertTrue(all(row["last_seen_ns"] == 1_000_000_000 for row in report["rescue_snapshot"]["incidents"]))
        self.assertEqual(report["rescue_snapshot"]["spatial_layers"], [])
        self.assertEqual(runtime.poll()["last_timestamp_ns"], 2_000_000_000)
        self.assertEqual(runtime.poll()["state"], "completed")
        self.assertEqual(pipeline.closes, 1)

    def test_pre_roll_is_consumed_but_cached_negative_sources_are_unlocalized_unknown(self):
        runtime, pipeline = self.runtime([
            observation(-.1, 1), observation(0., 2, stamp=-.1, cached=True, include_inference=True),
            observation(1., 3, include_inference=True),
        ])
        tick = runtime.poll()
        data = tick["current"]
        self.assertEqual(tick["last_timestamp_ns"], 0)
        self.assertEqual(data["pre_roll_ticks_processed"], 1)
        self.assertEqual(pipeline.reads, 3)
        obs, = data["observations"]
        self.assertEqual(obs["fusion"]["assessments"][0]["contributions"][0]["evidence"]["source_timestamp_seconds"], -.1)
        self.assertTrue(all(event["information_kind"] == "unknown" for event in obs["rescue_events"]))
        self.assertFalse(runtime.assess()["data"]["rescue_snapshot"]["incidents"])
        valid, = runtime.poll()["current"]["observations"]
        self.assertTrue(any(event["information_kind"] == "inferred" for event in valid["rescue_events"]))
        self.assertTrue(all(ev["source_timestamp_ns"] >= 0 for event in valid["rescue_events"] for ev in event["evidence"]))
        self.assertTrue(all(event["location"] is None for event in valid["rescue_events"]))

    def test_tick_metadata_excludes_raw_sensor_and_detector_arrays(self):
        runtime, _ = self.runtime([observation(0., 1)])
        tick = runtime.poll()["current"]
        payload = json.dumps(tick, allow_nan=False)
        self.assertNotIn('"mask"', payload)
        self.assertNotIn('"frame"', payload)
        self.assertNotIn('"samples"', payload)
        self.assertNotIn('"rescue_snapshot"', payload)
        self.assertNotIn('"incidents"', payload)

    def test_stale_sample_and_stale_tracker_report_are_rejected(self):
        identity = MissionIdentity("fire_scene_01", "fire-test")
        source = RecordedFireSource(identity, Sequence([observation(0., 1), observation(1., 2)]), provenance="fixture")
        self.addCleanup(source.close)
        first = source.advance()
        old_snapshot = source.assess(first).data["rescue_snapshot"]
        second = source.advance()
        with self.assertRaisesRegex(ValueError, "exact current sample"):
            source.assess(first)
        with patch.object(source._tracker, "snapshot", return_value=old_snapshot):
            with self.assertRaisesRegex(ValueError, "current decision"):
                source.assess(second)

    def test_stale_priority_report_rejected_before_wrapping(self):
        runtime, pipeline = self.runtime([observation(1., 1)])
        tick = runtime.poll()
        report = {"mission": tick["mission"], "timestamp_ns": 0}
        with patch("src.runtime.fire_source.prioritize_incidents", return_value=report):
            self.assertIsNone(runtime.assess())
        self.assertEqual(runtime.snapshot()["errors"][0]["stage"], "assess")
        self.assertEqual(pipeline.closes, 1)

    def test_overfull_tie_group_fails_explicitly_without_publishing(self):
        runtime, pipeline = self.runtime([observation(1., 1), observation(1., 2)], max_tied_observations=1)
        failed = runtime.poll()
        self.assertEqual(failed["state"], "failed")
        self.assertEqual(failed["processed_ticks"], 0)
        self.assertIn("timestamp group", failed["errors"][0]["message"])
        self.assertEqual(pipeline.closes, 1)

    def test_backward_source_clock_is_rejected_without_retiming(self):
        runtime, _ = self.runtime([observation(1., 1), observation(.5, 2)])
        failed = runtime.poll()
        self.assertEqual(failed["state"], "failed")
        self.assertIn("nondecreasing", failed["errors"][0]["message"])

    def test_lookahead_failure_and_interrupt_cleanup(self):
        for error in (OSError("read failed"), KeyboardInterrupt("interrupted")):
            with self.subTest(error=error):
                runtime, pipeline = self.runtime([observation(0., 1), error])
                if isinstance(error, KeyboardInterrupt):
                    with self.assertRaises(KeyboardInterrupt):
                        runtime.poll()
                else:
                    runtime.poll()
                self.assertEqual(runtime.snapshot()["state"], "failed")
                self.assertIsNone(runtime.snapshot()["current"])
                self.assertEqual(pipeline.closes, 1)


class ProductionFireCompositionTests(unittest.TestCase):
    config = {"mission_id": "fire_scene_01", "mission_type": "fire", "provenance": "fixture configuration"}

    def setUp(self):
        self.acquisitions = []
        self.detectors = []
        self.perceptions = []

    def fake_acquisition(self, _):
        source = Sequence([fire_input(0.), fire_input(1.), fire_input(2.)])
        self.acquisitions.append(source)
        return source

    def fake_perception(self, source, config, *, failure_injector):
        class Detector:
            def infer(self, frame):
                if frame is None:
                    return DetectionResult("unavailable")
                return DetectionResult("success", (
                    Detection(0, "person", .9, (2., 2., 15., 25.), frame.sensor_id, frame.timestamp_seconds,
                              {"model": "fixture"}),
                ))

        detector = Detector()
        self.detectors.append(detector)
        perception = PerceptionPipeline(source, config, detectors={"person": detector, "fire": None,
                                                                   "acoustic": None},
                                         failure_injector=failure_injector)
        self.perceptions.append(perception)
        return perception

    def test_factory_restarts_fresh_production_state_and_reports_sensor_failure(self):
        with (patch("src.runtime.fire_source.load_config", return_value=self.config),
              patch("src.runtime.fire_source.build_pipeline", side_effect=self.fake_acquisition),
              patch("src.perception.perception_pipeline.PerceptionPipeline", side_effect=self.fake_perception),
              patch.object(FailureInjector, "from_file", side_effect=lambda _: FailureInjector([
                  FailureInterval("rgb", FailureMode.UNAVAILABLE, 1., 2.),
              ]))):
            runtime = create_recorded_fire_runtime(failure_config_path="fixture")
            self.addCleanup(runtime.stop)
            runtime.start()
            first = runtime.poll()
            report = runtime.assess()["data"]
            self.assertTrue(any(row["kind"] == "person" for row in report["rescue_snapshot"]["incidents"]))
            failure, = runtime.poll()["current"]["observations"]
            self.assertIsNone(failure["frames"]["rgb"])
            self.assertTrue(any(s["modality"] == "rgb" and s["state"] == "unavailable"
                                for s in failure["health"]["observations"]))
            self.assertTrue(any(s["modality"] == "rgb" and s["state"] == "unavailable"
                                for s in failure["recovery"]["observations"]))
            self.assertTrue(any(event["kind"] == "person" and event["information_kind"] == "unknown"
                                for event in failure["rescue_events"]))
            runtime.restart()
            restarted = runtime.poll()
            self.assertEqual(restarted["last_timestamp_ns"], first["last_timestamp_ns"])
            self.assertNotEqual(restarted["mission"]["clock_id"], first["mission"]["clock_id"])
            self.assertEqual(runtime.assess()["data"]["rescue_snapshot"]["incidents"][0]["track_id"], 1)
            self.assertIsNot(self.detectors[0], self.detectors[1])
            self.assertIsNot(self.perceptions[0].health_monitor, self.perceptions[1].health_monitor)
            self.assertEqual(self.acquisitions[0].closes, 1)
            runtime.stop()
            self.assertEqual(self.acquisitions[1].closes, 1)

    def test_internal_eof_cleanup_interrupt_is_retained_and_closes_remaining_readers(self):
        rgb = Sequence(close_error=KeyboardInterrupt("RGB close interrupted"))
        thermal = Sequence()
        rgb.sensor_id, thermal.sensor_id = "rgb", "thermal"
        gas, temperature, audio = Sequence(), Sequence(), Sequence()
        replay = ReplayEngine((rgb, thermal))
        with (patch("src.acquisition.environment_pipeline.NumericSensor", side_effect=(gas, temperature)),
              patch("src.acquisition.mission_pipeline.AudioSensor", return_value=audio)):
            acquisition = MissionPipeline(EnvironmentPipeline(replay, "gas", "temperature"), "audio")
        with (patch("src.runtime.fire_source.load_config", return_value=self.config),
              patch("src.runtime.fire_source.build_pipeline", return_value=acquisition),
              patch("src.perception.perception_pipeline.PerceptionPipeline", side_effect=self.fake_perception)):
            runtime = create_recorded_fire_runtime()
            runtime.start()
        # Production perception closes eagerly at EOF. The runtime must still
        # see uncertain cleanup through a subsequent adapter close.
        reader = Sequence()
        self.perceptions[0]._speech_audio = reader
        with self.assertRaises(KeyboardInterrupt):
            runtime.poll()
        self.assertEqual([resource.closes for resource in (rgb, thermal, gas, temperature, audio, reader)],
                         [1, 1, 1, 1, 1, 1])
        self.assertTrue(runtime.snapshot()["cleanup_uncertain"])
        with self.assertRaises(RuntimeError):
            runtime.restart()

    def test_lookahead_keeps_equal_time_group_eligible_for_operator_dropout(self):
        acquisition = Sequence([fire_input(0.), fire_input(1.), fire_input(1.), fire_input(2.)])
        with (patch("src.runtime.fire_source.load_config", return_value={**self.config, "paths": {"rgb": "rgb"}}),
              patch("src.runtime.fire_source.build_pipeline", return_value=acquisition),
              patch("src.perception.perception_pipeline.PerceptionPipeline", side_effect=self.fake_perception)):
            player = PlaybackController(create_recorded_fire_runtime(), speed=None)
            identity = player.start(paused=True)["runtime"]["mission"]
        self.addCleanup(player.stop)
        first = player.step()
        self.assertEqual(acquisition.reads, 2)
        self.assertEqual(self.perceptions[0]._last_time, 0.)
        scope = {key: identity[key] for key in ("mission_id", "clock_id")}
        queued = player.sensor_override(**scope, operation="disable", expected_revision=0,
                                        command_id="drop-rgb", sensors=["rgb"])
        self.assertEqual(queued["runtime"], first["runtime"])
        affected = player.step()
        self.assertEqual(affected["runtime"]["last_timestamp_ns"], 1_000_000_000)
        rows = affected["runtime"]["current"]["observations"]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["frames"]["rgb"] is None for row in rows))
        self.assertTrue(all(event["information_kind"] != "observed"
                            for row in rows for event in row["rescue_events"] if event["kind"] == "person"))
        player.sensor_override(**scope, operation="restore", expected_revision=1,
                               command_id="restore-rgb", sensors=["rgb"])
        row, = player.step()["runtime"]["current"]["observations"]
        self.assertIsNotNone(row["frames"]["rgb"])
        self.assertTrue(any(sensor["modality"] == "rgb" and sensor["state"] == "recovering"
                            for sensor in row["recovery"]["observations"]))


if __name__ == "__main__":
    unittest.main()
