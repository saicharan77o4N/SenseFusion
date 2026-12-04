import json
import unittest
from dataclasses import replace
from types import SimpleNamespace

from src.fusion import (
    Evidence, EvidenceContribution, EvidencePolarity, FusedAssessment, FusedObservation,
    FusionReport, InferenceObservation, InformationKind, MissingSensorReport,
    ReconstructionObservation, ReconstructionSource,
)
from src.perception.environment_detector import EnvironmentalMetricEvidence, TriggeredRule
from src.perception.perception_pipeline import ComponentResult
from src.rescue import EventKind, MissionIdentity, SpatialMethod, SpatialObservation, SpatialReference, events_from_fusion
from tests.test_trajectory_cache import decision


SECOND = 1_000_000_000


def evidence(task, *, semantic=None, stamp=4.5, detection_id="candidate", **kwargs):
    return Evidence(task, "sensor", "rgb", "detector", stamp, .8, EvidencePolarity.POSITIVE,
                    "frame-42", "revision-1", semantic or task,
                    model_provenance={"model": "fixture"}, sensor_provenance={"source": "fixture"},
                    detection_id=detection_id, **kwargs)


def assessment(task, *items, support=None):
    contributions = tuple(EvidenceContribution(item, .5, .8, .7, 1., "success", True, True, .45, ())
                          for item in items)
    return FusedAssessment(task, .45 if items else support, .6, ("uncalibrated_support",), (),
                           contributions, (), ())


def fused(*assessments, components=None):
    perception = SimpleNamespace(timestamp_seconds=5., components=components or {})
    return FusedObservation(perception, FusionReport(5., assessments))


class RescueEventTests(unittest.TestCase):
    def setUp(self):
        self.mission = MissionIdentity("fire_scene_01", "fire-replay-1")
        self.synthetic = MissionIdentity("simulator", "sim-run-1", synthetic=True)
        self.input = fused(assessment("person", evidence("person", bbox_xyxy=(10, 10, 20, 20))))
        self.event, = events_from_fusion(self.input, self.mission)
        self.simulated_event, = events_from_fusion(self.input, self.synthetic)
        self.reference = SpatialReference(self.synthetic, "lidar_segment_0", "lidar_origin", 0)
        target = self.simulated_event.evidence[0]
        self.fix = SpatialObservation(
            self.reference, "synthetic-depth-42", target.evidence_id, target.source_timestamp_ns,
            target.source_timestamp_ns, (4., 8., 1.), .3, SpatialMethod.SYNTHETIC_TRUTH,
            "simulator target geometry",
        )

    def test_observed_detection_remains_unlocalized_with_vehicle_position_alone(self):
        nav = decision(5 * SECOND, (1., 2., 3.))
        ref = SpatialReference.from_navigation(self.mission, nav)
        self.assertEqual(ref.position_origin, "lidar_origin")
        self.assertIsNone(self.event.with_spatial_evidence(None, ref).location)
        self.assertEqual(self.event.information_kind, InformationKind.OBSERVED)
        serialized = self.event.to_dict()
        self.assertEqual(serialized["localization_status"], "unlocalized")
        self.assertEqual(serialized["decision_timestamp_ns"], 5 * SECOND)
        self.assertEqual(serialized["evidence"][0]["source_timestamp_ns"], 4.5 * SECOND)
        self.assertEqual(serialized["evidence"][0]["bbox_xyxy"], [10, 10, 20, 20])
        self.assertEqual(serialized["evidence"][0]["reliability"], .7)
        self.assertTrue(serialized["evidence"][0]["cached"])
        self.assertEqual(serialized["evidence"][0]["provenance"]["model"]["model"], "fixture")
        self.assertIsNone(SpatialReference.from_navigation(
            self.mission, replace(nav, state=replace(nav.state, position_kind="predicted"))))

    def test_valid_synthetic_fix_round_trips_and_is_linked_to_one_detection(self):
        localized = self.simulated_event.with_spatial_evidence(self.fix, self.reference)
        payload = json.loads(localized.to_json())
        self.assertEqual(payload["localization_status"], "localized")
        self.assertTrue(payload["mission"]["synthetic"])
        self.assertEqual(payload["location"]["method"], "synthetic_truth")
        self.assertEqual(payload["location"]["position_m"], [4., 8., 1.])
        self.assertEqual(payload["location"]["uncertainty_m"], .3)
        other, = events_from_fusion(fused(assessment("person", evidence(
            "person", detection_id="other", bbox_xyxy=(25, 25, 35, 35)))), self.synthetic)
        self.assertEqual(other.with_spatial_evidence(self.fix, self.reference).localization_reason,
                         "target_evidence_mismatch")

    def test_independent_recorded_missions_and_clocks_cannot_share_a_fix(self):
        for mission in (MissionIdentity("newer_college_01", "fire-replay-1"),
                        MissionIdentity("fire_scene_01", "fire-replay-2"), self.synthetic):
            with self.subTest(mission=mission):
                ref = replace(self.reference, mission=mission)
                result = self.event.with_spatial_evidence(replace(self.fix, reference=ref), ref)
                self.assertIsNone(result.location)
                self.assertEqual(result.localization_reason, "mission_or_clock_mismatch")

    def test_fix_must_match_the_frame_origin_and_segment(self):
        for changes in ({"coordinate_frame": "lidar_segment_1"}, {"position_origin": "imu_origin"},
                        {"segment": 1}):
            with self.subTest(changes=changes):
                ref = replace(self.reference, **changes)
                result = self.simulated_event.with_spatial_evidence(
                    replace(self.fix, reference=ref), self.reference)
                self.assertEqual(result.localization_reason, "frame_origin_or_segment_mismatch")
                self.assertIsNone(result.location)

    def test_stale_future_and_unsynchronized_evidence_is_rejected(self):
        for stamp, reason in (
            (3 * SECOND, "spatial_evidence_stale_or_future"),
            (6 * SECOND, "spatial_evidence_stale_or_future"),
            (4_501_000_000, "spatial_evidence_unsynchronized"),
        ):
            with self.subTest(stamp=stamp):
                result = self.simulated_event.with_spatial_evidence(
                    replace(self.fix, timestamp_ns=stamp), self.reference)
                self.assertEqual(result.localization_reason, reason)
                self.assertIsNone(result.location)
        result = self.simulated_event.with_spatial_evidence(self.fix, self.reference, max_age_ns=10)
        self.assertEqual(result.localization_reason, "spatial_evidence_stale_or_future")

    def test_inferred_and_unknown_events_cannot_inherit_coordinates(self):
        distress = evidence("distress", semantic="scream")
        report = MissingSensorReport(5., (InferenceObservation(
            "human_presence", InformationKind.INFERRED, 5., .2, "audio_distress_to_person",
            (distress,), ("qualitative cue",), ("uncalibrated",)),), ())
        result, _ = events_from_fusion(fused(assessment("person"), assessment("distress", distress)),
                                       self.synthetic, missing=report)
        self.assertEqual(result.information_kind, InformationKind.INFERRED)
        self.assertEqual(result.inference_method, "audio_distress_to_person")
        self.assertEqual(result.evidence[0].semantic, "scream")
        self.assertEqual(result.evidence[0].reliability, .7)
        fix = replace(self.fix, target_evidence_id=result.evidence[0].evidence_id)
        self.assertEqual(result.with_spatial_evidence(fix, self.reference).localization_reason,
                         "event_target_unobserved")
        unknown, = events_from_fusion(fused(assessment("thermal_hazard")), self.synthetic)
        self.assertEqual(unknown.information_kind, InformationKind.UNKNOWN)
        self.assertEqual(unknown.with_spatial_evidence(self.fix, self.reference).localization_reason,
                         "event_target_unobserved")

    def test_synthetic_truth_cannot_localize_a_recorded_event(self):
        reference = replace(self.reference, mission=self.mission)
        fix = replace(self.fix, reference=reference)
        self.assertEqual(self.event.with_spatial_evidence(fix, reference).localization_reason,
                         "spatial_evidence_invalid")
        self.assertIsNotNone(self.event.with_spatial_evidence(replace(
            fix, method=SpatialMethod.TRIANGULATION, provenance="independent triangulation fixture"),
            reference).location)

    def test_task_coverage_preserves_environmental_rules_and_explosion_like_label(self):
        gas = replace(evidence("gas_co", semantic="co_ppm", measurement=100., units="ppm",
                               measurement_status="current"), detector="environment_gas", modality="gas")
        rule = TriggeredRule("demo_co_critical", ">=", 100., "critical")
        metric = EnvironmentalMetricEvidence("co_ppm", "current", 100., "ppm", "critical",
                                             (rule,), "sensor", 4.5, .5, {}, "unknown", ("demo only",))
        tasks = ("person", "fire", "smoke", "thermal_hazard", "distress", "explosion_like", "temperature_hazard")
        inputs = fused(*(assessment(task, evidence(task)) for task in tasks), assessment("gas_co", gas),
                       components={"environment_gas": ComponentResult("success", evidence={"co_ppm": metric})})
        events = events_from_fusion(inputs, self.mission)
        self.assertEqual({event.kind for event in events}, set(EventKind))
        self.assertEqual(next(e for e in events if e.kind is EventKind.EXPLOSION).semantic, "explosion_like")
        gas_event = next(event for event in events if event.kind is EventKind.HAZARDOUS_GAS)
        self.assertEqual(gas_event.severity, "critical")
        self.assertEqual(gas_event.provenance["rule_ids"], ["demo_co_critical"])
        self.assertEqual(gas_event.evidence[0].measurement, 100.)

    def test_numeric_reconstruction_preserves_uncertainty_without_escalating_severity(self):
        source = ReconstructionSource("gas", 4., 110., {"simulated": True}, .8)
        estimate = ReconstructionObservation(
            "co_ppm", InformationKind.INFERRED, 5., 110., "ppm", "persistence", (4.,),
            "gas", {"method": "persistence"}, (100., 120.), ("short horizon",), .5, (source,))
        report = MissingSensorReport(5., (), (estimate,))
        unknown, reconstructed = events_from_fusion(
            fused(assessment("gas_co")), self.mission, missing=report)
        self.assertEqual(unknown.information_kind, InformationKind.UNKNOWN)
        self.assertEqual(reconstructed.semantic, "measurement_estimate")
        self.assertEqual(reconstructed.severity, "unknown")
        self.assertEqual(reconstructed.to_dict()["estimate_range"], [100., 120.])
        self.assertEqual(reconstructed.evidence[0].reliability, .8)
        self.assertIsNone(reconstructed.location)


if __name__ == "__main__":
    unittest.main()
