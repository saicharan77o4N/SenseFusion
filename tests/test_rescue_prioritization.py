import json
import unittest
from dataclasses import replace

import numpy as np

from src.rescue import (
    EventKind, ExtentMethod, HazardExtent, InformationKind, PriorityConfig, RescueRouteEvaluator,
    SpatialReference, prioritize_incidents,
)
from tests import test_rescue_tracking, test_route_validator


SECOND = 1_000_000_000


class RescuePriorityTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_rescue_tracking.RescueTrackingTests()
        self.fixture.setUp()
        self.tracker = self.fixture.tracker

    def test_default_priorities_prefer_critical_hazards_distress_and_people(self):
        rows = [
            self.fixture.event("smoke", SECOND, kind=EventKind.SMOKE, severity="low"),
            self.fixture.event("person", SECOND, kind=EventKind.PERSON, severity="unknown"),
            self.fixture.event("distress", SECOND, kind=EventKind.DISTRESS, severity="unknown"),
            self.fixture.event("gas", SECOND, kind=EventKind.HAZARDOUS_GAS, severity="critical"),
        ]
        self.tracker.update(SECOND, rows)
        report = prioritize_incidents(self.tracker.snapshot(), SECOND)
        self.assertEqual([row["kind"] for row in report["incidents"]],
                         ["hazardous_gas", "distress", "person", "smoke"])
        self.assertEqual(report["score_semantics"], "heuristic_operator_attention")

    def test_ordering_uses_reliability_and_freshness_and_is_configurable(self):
        a = self.fixture.event("older", SECOND, source="first")
        b = self.fixture.event("recent", 2 * SECOND, source="second")
        b = replace(b, evidence=(replace(b.evidence[0], reliability=.75),))
        self.tracker.update(2 * SECOND, (b, a))
        report = prioritize_incidents(self.tracker.snapshot(), 2 * SECOND)
        ranked = report["incidents"]
        self.assertEqual([row["latest_event"]["event_id"] for row in ranked], ["recent", "older"])
        for term in ("reliability", "freshness"):
            self.assertGreater(ranked[0]["priority_components"][term], ranked[1]["priority_components"][term])
        config = replace(PriorityConfig(), reliability_points=0., freshness_points=0.)
        revised = prioritize_incidents(self.tracker.snapshot(), 2 * SECOND, config=config)["incidents"]
        self.assertEqual(revised[0]["priority_score"], revised[1]["priority_score"])

    def test_stale_critical_is_retained_with_attention_flag(self):
        critical = self.fixture.event("critical", SECOND, kind=EventKind.HAZARDOUS_GAS, severity="critical")
        self.tracker.update(SECOND, (critical,))
        self.tracker.update(7 * SECOND, (self.fixture.event("new", 7 * SECOND, severity="low"),))
        report = prioritize_incidents(self.tracker.snapshot(), 7 * SECOND)
        alert = report["incidents"][0]
        self.assertEqual(alert["latest_event"]["event_id"], "critical")
        self.assertEqual(alert["state"], "stale")
        self.assertTrue(alert["stale_high_severity_attention"])
        self.assertEqual(alert["priority_components"]["freshness"], 0.)

    def test_labels_keep_detector_inferred_and_unknown_separate(self):
        observed = self.fixture.event("obs", SECOND)
        inferred = self.fixture.event("inference", SECOND, information=InformationKind.INFERRED)
        unknown = replace(self.fixture.event("unknown", SECOND, kind=EventKind.THERMAL_HAZARD),
                          information_kind=InformationKind.UNKNOWN, evidence=(), severity="unknown")
        self.tracker.update(SECOND, (inferred, observed, unknown))
        rows = prioritize_incidents(self.tracker.snapshot(), SECOND, unknown_events=(unknown, unknown))["incidents"]
        self.assertEqual([row["evidence_status"] for row in rows], ["detector_supported", "inferred", "unknown"])
        self.assertEqual([row["information_kind"] for row in rows], ["observed", "inferred", "unknown"])
        self.assertIsNone(rows[-1]["track_id"])
        self.assertIsNone(rows[-1]["reliability"])


class RescueRouteIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_rescue_tracking.RescueTrackingTests()
        self.fixture.setUp()
        self.tracker = self.fixture.tracker
        self.navigation = test_route_validator.RouteValidatorTests()
        self.navigation.setUp()
        self.reference = SpatialReference(self.fixture.mission, "lidar_segment_0", "lidar_origin", 0)
        self.now = self.navigation.current.state.timestamp_ns
        self.evaluator = RescueRouteEvaluator(validator=self.navigation.validator)
        self.location = (1.98, 0., 0.)
        self.hazard = self.fixture.event("fire", self.now, frame=self.reference,
                                         position=self.location, severity="critical")

    def extent(self, event=None):
        event = self.hazard if event is None else event
        return HazardExtent(
            1, self.reference, "boundary-1", event.evidence[0].evidence_id, self.now,
            self.location, .12, .04, ExtentMethod.SYNTHETIC_TRUTH, "synthetic surveyed boundary",
        )

    def evaluate(self, *, extents=(), reference=None, lidar=None, coverage=None, evaluator=None):
        nav = self.navigation
        evaluator = self.evaluator if evaluator is None else evaluator
        report = evaluator.evaluate(
            self.tracker.snapshot(), nav.route, nav.current, self.reference if reference is None else reference,
            hazard_extents=extents, lidar_observations=(nav.lidar if lidar is None else lidar,),
            coverage=(nav.obstacle_coverage, nav.hazard_coverage) if coverage is None else coverage,
        )
        return json.loads(json.dumps(report, allow_nan=False))["route_impact"]

    def test_independent_extent_produces_a_hazard_zone_without_coverage(self):
        self.tracker.update(self.now, (self.hazard,))
        impact = self.evaluate(extents=(self.extent(),), coverage=())
        zone, = impact["accepted_zones"]
        self.assertEqual(zone["radius_m"], .12)
        self.assertAlmostEqual(zone["uncertainty_m"], .14)
        self.assertEqual(zone["severity"], "critical")
        self.assertTrue(zone["spatially_localized"])
        self.assertEqual(impact["status"], "hazardous")
        self.assertEqual(impact["hazard_matches"], [{"segment_index": 0, "zone_ids": ["rescue:1"]}])
        self.assertEqual(impact["validation"]["evidence_coverage"], 0.)

    def test_blocked_return_route_preserves_obstacle_and_hazard_causes(self):
        self.tracker.update(self.now, (self.hazard,))
        lidar = self.navigation.evidence(np.array([[-.05, .1, 0.], [5., 5., 1.]]))
        impact = self.evaluate(extents=(self.extent(),), lidar=lidar)
        self.assertEqual(impact["status"], "blocked")
        self.assertEqual(impact["blocked_segments"], [0])
        self.assertEqual(impact["hazard_matches"], [{"segment_index": 0, "zone_ids": ["rescue:1"]}])

    def test_missing_extent_stays_warning_and_prevents_clearance(self):
        self.tracker.update(self.now, (self.hazard,))
        impact = self.evaluate()
        self.assertEqual(impact["status"], "unknown")
        self.assertEqual(impact["accepted_zones"], [])
        self.assertEqual(impact["warnings"][0]["reason"], "hazard_extent_missing")
        self.assertEqual(impact["warnings"][0]["segment_indices"], [])
        self.assertTrue(impact["hazard_coverage_withheld"])

    def test_resolved_incident_leaves_independently_supported_coverage_intact(self):
        self.tracker.update(self.now, (self.hazard,))
        self.tracker.resolve(1, self.now, provenance="verified operator confirmation")
        impact = self.evaluate(extents=(self.extent(),))
        self.assertEqual(impact["status"], "provisionally_clear")
        self.assertEqual(impact["accepted_zones"], [])
        self.assertEqual(impact["warnings"], [])
        self.assertFalse(impact["hazard_coverage_withheld"])

    def test_incompatible_frames_origins_and_segments_cannot_project(self):
        for reference in (replace(self.reference, coordinate_frame="other"),
                          replace(self.reference, position_origin="imu_origin"), replace(self.reference, segment=1)):
            with self.subTest(reference=reference):
                self.fixture.setUp()
                self.tracker = self.fixture.tracker
                event = self.fixture.event("other", self.now, frame=reference, position=self.location)
                self.tracker.update(self.now, (event,))
                impact = self.evaluate(extents=(replace(self.extent(event), reference=reference),))
                self.assertEqual(impact["warnings"][0]["reason"], "hazard_frame_origin_or_segment_mismatch")
                self.assertEqual(impact["hazard_matches"], [])

    def test_route_from_different_mission_or_clock_cannot_project(self):
        self.tracker.update(self.now, (self.hazard,))
        for mission in (replace(self.reference.mission, mission_id="other"),
                        replace(self.reference.mission, clock_id="other")):
            with self.subTest(mission=mission):
                impact = self.evaluate(extents=(self.extent(),), reference=replace(self.reference, mission=mission))
                self.assertEqual(impact["warnings"][0]["reason"], "route_mission_or_clock_mismatch")
                self.assertEqual(impact["accepted_zones"], [])

    def test_unlocalized_and_inferred_hazards_are_warnings_without_segment_assignment(self):
        observed = self.fixture.event("gas", self.now, kind=EventKind.HAZARDOUS_GAS)
        inferred = self.fixture.event("cue", self.now, information=InformationKind.INFERRED)
        self.tracker.update(self.now, (observed, inferred))
        impact = self.evaluate()
        self.assertEqual({warning["reason"] for warning in impact["warnings"]},
                         {"hazard_unlocalized", "hazard_inferred"})
        self.assertTrue(all(not warning["segment_indices"] for warning in impact["warnings"]))
        self.assertEqual(impact["accepted_zones"], [])
        self.assertEqual(impact["status"], "unknown")

    def test_extent_must_be_current_independent_and_bound_to_hazard(self):
        self.tracker.update(self.now, (self.hazard,))
        for changes, reason in (
            ({"timestamp_ns": 4}, "hazard_evidence_stale_or_future"),
            ({"timestamp_ns": 2}, "extent_unsynchronized"),
            ({"target_evidence_id": "other-detection"}, "extent_not_independent_or_target_mismatch"),
            ({"extent_id": self.hazard.location.measurement_id}, "extent_not_independent_or_target_mismatch"),
            ({"radius_m": 0.}, "extent_geometry_or_provenance_invalid"),
            ({"center_m": (100., 0., 0.)}, "extent_disagrees_with_localized_point"),
        ):
            with self.subTest(changes=changes):
                impact = self.evaluate(extents=(replace(self.extent(), **changes),))
                self.assertEqual(impact["warnings"][0]["reason"], reason)
                self.assertEqual(impact["accepted_zones"], [])
        strict_age = RescueRouteEvaluator(validator=self.navigation.validator, max_evidence_age_ns=1)
        impact = self.evaluate(extents=(replace(self.extent(), timestamp_ns=1),), evaluator=strict_age)
        self.assertEqual(impact["warnings"][0]["reason"], "hazard_evidence_stale_or_future")

    def test_stale_track_stays_visible_and_cannot_supply_a_zone(self):
        tracker_config = replace(self.tracker.config, stale_after_ns=1)
        self.tracker = type(self.tracker)(self.fixture.mission, tracker_config)
        event = self.fixture.event("old", 1, frame=self.reference, position=self.location, severity="critical")
        self.tracker.update(1, (event,))
        self.tracker.update(self.now)
        impact = self.evaluate(extents=(replace(self.extent(event), timestamp_ns=1),))
        self.assertEqual(impact["warnings"][0]["reason"], "hazard_track_stale")
        self.assertEqual(impact["accepted_zones"], [])
        self.assertEqual(impact["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
