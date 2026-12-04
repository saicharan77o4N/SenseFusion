import json
import unittest
from dataclasses import replace

from src.rescue import (
    EventEvidence, EventKind, InformationKind, MissionIdentity, RescueEvent, RescueTracker,
    SpatialMethod, SpatialObservation, SpatialReference, TrackingConfig,
)


SECOND = 1_000_000_000


class RescueTrackingTests(unittest.TestCase):
    def setUp(self):
        self.mission = MissionIdentity("sim", "replay-1", synthetic=True)
        self.frame = SpatialReference(self.mission, "local", "lidar_origin", 0)
        self.tracker = RescueTracker(self.mission)

    def event(self, name, stamp, *, kind=EventKind.FIRE, semantic=None, source="camera",
              bbox=(0., 0., 10., 10.), severity="warning", information=InformationKind.OBSERVED,
              frame=None, position=(0., 0., 0.), uncertainty=.1):
        evidence = EventEvidence(
            "evidence-" + name, stamp, source, "rgb", "detector", semantic or kind.value,
            measurement_id=f"{source}-{stamp}", detection_id=name, polarity="positive",
            bbox_xyxy=bbox, reliability=.7, provenance={"fixture": name},
        )
        event = RescueEvent(name, self.mission, kind, semantic or kind.value, information, stamp,
                            (evidence,), support=.6, severity=severity, uncertainty=("uncalibrated",))
        if frame is None:
            return event
        fix = SpatialObservation(frame, "spatial-" + name, evidence.evidence_id, stamp, stamp,
                                 position, uncertainty, SpatialMethod.SYNTHETIC_TRUTH, "target geometry fixture")
        return event.with_spatial_evidence(fix, frame)

    def test_retained_repeats_and_overlapping_detector_outputs_count_once(self):
        first = self.event("a", SECOND)
        revised = self.event("b", SECOND, bbox=(.05, .05, 10.05, 10.05))
        revised = replace(revised, evidence=(replace(revised.evidence[0], detector="second detector"),))
        self.tracker.update(SECOND, (revised, first, first))
        retained = replace(first, decision_timestamp_ns=2 * SECOND,
                           evidence=(replace(first.evidence[0], cached=True),))
        self.tracker.update(2 * SECOND, (retained, revised))
        incident, = self.tracker.snapshot()["incidents"]
        self.assertEqual(incident["observation_count"], 1)
        self.assertEqual(incident["last_seen_ns"], SECOND)
        self.assertEqual(incident["observations"][0]["evidence"][0]["provenance"], {"fixture": "a"})

    def test_partially_overlapping_inference_does_not_create_another_alert(self):
        first = self.event("a", SECOND, kind=EventKind.PERSON, information=InformationKind.INFERRED)
        second = self.event("b", 2 * SECOND, kind=EventKind.PERSON, information=InformationKind.INFERRED)
        overlap = replace(second, evidence=first.evidence + second.evidence)
        self.tracker.update(SECOND, (first,))
        self.tracker.update(2 * SECOND, (overlap,))
        incident, = self.tracker.snapshot()["incidents"]
        self.assertEqual(incident["observation_count"], 1)
        self.assertEqual(incident["information_kind"], "inferred")

    def test_moving_person_associates_with_compatible_spatial_evidence(self):
        for index, x in enumerate((0., 1., 2.), 1):
            event = self.event(str(index), index * SECOND, kind=EventKind.PERSON, frame=self.frame,
                               position=(x, 0., 0.), bbox=(x * 30, 1, x * 30 + 5, 10))
            self.tracker.update(index * SECOND, (event,))
        snapshot = self.tracker.snapshot()
        layer, = snapshot["spatial_layers"]
        track, = layer["other_tracks"]
        self.assertEqual(track["observation_count"], 3)
        self.assertEqual(track["first_seen_ns"], SECOND)
        self.assertEqual(track["last_seen_ns"], 3 * SECOND)
        self.assertEqual(track["observations"][-1]["location"]["position_m"], [2., 0., 0.])
        self.assertEqual(snapshot["incidents"], [])
        self.assertNotIn("person_count", snapshot)

    def test_two_separate_people_on_one_camera_frame_remain_separate_tracks(self):
        left = self.event("left", SECOND, kind=EventKind.PERSON)
        right = self.event("right", SECOND, kind=EventKind.PERSON, bbox=(30, 0, 40, 10))
        self.tracker.update(SECOND, (left, right))
        snapshot = self.tracker.snapshot()
        self.assertEqual(len(snapshot["incidents"]), 2)
        self.assertTrue(all(track["observation_count"] == 1 for track in snapshot["incidents"]))
        self.assertEqual(snapshot["spatial_layers"], [])

    def test_escalating_localized_hazard_keeps_severity_and_provenance(self):
        self.tracker.update(SECOND, (self.event("a", SECOND, frame=self.frame),))
        escalation = self.event("b", 2 * SECOND, frame=self.frame, severity="critical", position=(.1, 0, 0))
        self.tracker.update(2 * SECOND, (escalation,))
        result = json.loads(self.tracker.to_json())
        layer, = result["spatial_layers"]
        self.assertTrue(layer["reference"]["mission"]["synthetic"])
        hazard, = layer["hazards"]
        self.assertEqual(hazard["information_kind"], "observed")
        self.assertEqual(hazard["severity"], "critical")
        self.assertEqual(hazard["severity_history"], [
            {"timestamp_ns": SECOND, "severity": "warning"},
            {"timestamp_ns": 2 * SECOND, "severity": "critical"},
        ])
        last = hazard["observations"][-1]
        self.assertEqual(last["location"]["method"], "synthetic_truth")
        self.assertEqual(last["location"]["uncertainty_m"], .1)
        self.assertEqual(last["uncertainty"], ["uncalibrated"])
        self.assertEqual(last["evidence"][0]["reliability"], .7)

    def test_sensor_failure_ages_tracks_and_resolution_requires_explicit_provenance(self):
        event = self.event("a", SECOND)
        self.tracker.update(SECOND, (event,))
        missing = replace(event, decision_timestamp_ns=3 * SECOND, information_kind=InformationKind.UNKNOWN,
                          evidence=())
        self.tracker.update(3 * SECOND, (missing,))
        incident, = self.tracker.snapshot()["incidents"]
        self.assertEqual(incident["state"], "active")
        self.tracker.update(6 * SECOND)
        incident, = self.tracker.snapshot()["incidents"]
        self.assertEqual(incident["state"], "stale")
        self.assertEqual(incident["last_seen_ns"], SECOND)
        with self.assertRaises(ValueError):
            self.tracker.resolve(incident["track_id"], 6 * SECOND, provenance="")
        self.tracker.resolve(incident["track_id"], 6 * SECOND, provenance="verified operator report")
        incident, = self.tracker.snapshot()["incidents"]
        self.assertEqual(incident["state"], "resolved")
        self.assertEqual(incident["resolution_provenance"], "verified operator report")
        new = self.event("new", 7 * SECOND)
        self.tracker.update(7 * SECOND, (event, new))
        self.assertEqual([record["state"] for record in self.tracker.snapshot()["incidents"]],
                         ["resolved", "active"])

    def test_reacquisition_of_a_stale_track_within_association_window(self):
        tracker = RescueTracker(self.mission, TrackingConfig(stale_after_ns=SECOND))
        tracker.update(SECOND, (self.event("a", SECOND),))
        tracker.update(2 * SECOND)
        self.assertEqual(tracker.snapshot()["incidents"][0]["state"], "stale")
        tracker.update(3 * SECOND, (self.event("new", 3 * SECOND),))
        incident, = tracker.snapshot()["incidents"]
        self.assertEqual(incident["state"], "active")
        self.assertEqual(incident["observation_count"], 2)

    def test_incompatible_missions_and_frames_stay_separate(self):
        first = self.event("a", SECOND, frame=self.frame)
        self.tracker.update(SECOND, (first,))
        new = self.event("b", 2 * SECOND, frame=self.frame)
        for mission in (MissionIdentity("another-mission", "replay-1"), replace(self.mission, clock_id="replay-2")):
            with self.subTest(mission=mission), self.assertRaises(ValueError):
                self.tracker.update(2 * SECOND, (new, replace(new, mission=mission)))
        self.assertEqual(self.tracker.snapshot()["timestamp_ns"], SECOND)
        for index, frame in enumerate((
            replace(self.frame, coordinate_frame="other"),
            replace(self.frame, position_origin="imu_origin"),
            replace(self.frame, segment=1),
        ), 2):
            self.tracker.update(index * SECOND, (self.event(str(index), index * SECOND, frame=frame),))
        self.assertEqual(len(self.tracker.snapshot()["spatial_layers"]), 4)
        self.assertTrue(all(layer["hazards"][0]["observation_count"] == 1
                            for layer in self.tracker.snapshot()["spatial_layers"]))

    def test_delayed_geometry_updates_matching_observation_without_duplicate_alert(self):
        event = self.event("a", SECOND)
        self.tracker.update(SECOND, (event,))
        localized = self.event("a", SECOND, frame=self.frame)
        self.tracker.update(2 * SECOND, (localized,))
        snapshot = self.tracker.snapshot()
        self.assertEqual(snapshot["incidents"], [])
        hazard, = snapshot["spatial_layers"][0]["hazards"]
        self.assertEqual(hazard["observation_count"], 1)
        self.assertEqual(hazard["last_seen_ns"], SECOND)

    def test_inferred_and_observed_tracks_remain_distinct(self):
        inferred = self.event("cue", SECOND, information=InformationKind.INFERRED)
        observed = self.event("visual", 2 * SECOND)
        self.tracker.update(SECOND, (inferred,))
        self.tracker.update(2 * SECOND, (observed,))
        self.assertEqual([record["information_kind"] for record in self.tracker.snapshot()["incidents"]],
                         ["inferred", "observed"])

    def test_association_gates_distance_time_and_source_identity(self):
        first = self.event("origin", SECOND, frame=self.frame)
        for new in (
            self.event("distant", 2 * SECOND, frame=self.frame, position=(3., 0., 0.)),
            self.event("unrelated-source", 2 * SECOND, frame=self.frame, source="other"),
            self.event("uncertain", 2 * SECOND, frame=self.frame, uncertainty=10.),
            self.event("outside-window", 5 * SECOND, frame=self.frame),
        ):
            with self.subTest(event=new.event_id):
                tracker = RescueTracker(self.mission)
                tracker.update(SECOND, (first,))
                tracker.update(new.decision_timestamp_ns, (new,))
                self.assertEqual(len(tracker.snapshot()["spatial_layers"][0]["hazards"]), 2)

    def test_bounded_history_and_track_eviction_preserve_lifetime_counts(self):
        tracker = RescueTracker(self.mission, TrackingConfig(max_tracks=2, history_capacity=2, dedup_capacity=4))
        for index in range(1, 5):
            tracker.update(index * SECOND, (self.event(str(index), index * SECOND),))
        incident, = tracker.snapshot()["incidents"]
        self.assertEqual(incident["observation_count"], 4)
        self.assertEqual(len(incident["observations"]), 2)
        self.assertEqual(incident["first_seen_ns"], SECOND)
        tracker.resolve(incident["track_id"], 4 * SECOND, provenance="confirmed")
        tracker.update(5 * SECOND, (self.event("fire", 5 * SECOND),))
        tracker.update(6 * SECOND, (self.event("smoke", 6 * SECOND, kind=EventKind.SMOKE),))
        snapshot = tracker.snapshot()
        self.assertEqual(snapshot["evicted_tracks"], 1)
        self.assertTrue(all(record["track_id"] != incident["track_id"] for record in snapshot["incidents"]))

    def test_out_of_order_and_expired_observations_do_not_create_duplicate_tracks(self):
        current = self.event("now", 3 * SECOND)
        self.tracker.update(3 * SECOND, (current,))
        self.tracker.update(3 * SECOND, (self.event("older", 2 * SECOND), self.event("expired", 0)))
        incident, = self.tracker.snapshot()["incidents"]
        self.assertEqual(incident["observation_count"], 1)
        self.assertEqual(incident["last_seen_ns"], 3 * SECOND)


if __name__ == "__main__":
    unittest.main()
