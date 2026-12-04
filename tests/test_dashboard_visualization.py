import unittest

from dashboard.visualization import project_incidents, project_tick


class DashboardVisualizationTests(unittest.TestCase):
    def test_sensor_catalog_and_simulated_failure_recovery(self):
        metric = dict(measurement=2.0, units="ppm", timestamp_seconds=1., state="current",
                      provenance={"source": "synthetic"})
        current = dict(observations=[dict(perception={"environment_gas": {"evidence": {"co_ppm": metric}}})],
                       sensor_deliveries={"gas": {"status": "frozen", "source_timestamp_ns": 1_000_000_000}})
        frozen = project_tick(current, 2_000_000_000, "synthetic")
        self.assertEqual(len(frozen["sensors"]), 8)
        self.assertEqual(frozen["sensors"][3]["health"], "stale")
        self.assertIsNone(frozen["measurements"][0]["value"])
        current["sensor_deliveries"]["gas"]["status"] = "current"
        restored = project_tick(current, 2_000_000_000, "synthetic")
        self.assertEqual(restored["measurements"][0]["value"], 2.)
        self.assertEqual(restored["measurements"][0]["provenance"], {"source": "synthetic"})

    def test_future_numeric_source_is_withheld(self):
        metric = dict(measurement=33., units="C", timestamp_seconds=3., state="current", provenance={})
        tick = dict(observations=[dict(perception={"environment_temperature": {"metrics": {"temperature_c": metric}}})])
        row = project_tick(tick, 2_000_000_000, "recorded_perception")["measurements"][0]
        self.assertEqual(row["kind"], "unknown")
        self.assertIsNone(row["source_timestamp_ns"])

    def test_observed_inferred_and_unknown_are_distinct_and_measured_values_win(self):
        now = 2_000_000_000
        source = dict(sensor_id="gas", timestamp_seconds=1., reliability=.7)
        base = dict(kind="inferred", timestamp_seconds=2., value=3., units="ppm", method="test",
                    uncertainty_range=(2., 4.), reasons=(), sources=[source])
        metric = dict(measurement=1., units="ppm", timestamp_seconds=1., state="current", provenance={})
        report = dict(reconstructions=[dict(base, metric="co_ppm"), dict(base, metric="h2s_ppm"),
                                       dict(base, metric="temperature_c", sources=[dict(source, timestamp_seconds=4.)])])
        view = project_tick(dict(observations=[dict(missing=report, perception={
            "environment_gas": {"metrics": {"co_ppm": metric}}})]), now, "recorded_perception")
        self.assertEqual([row["kind"] for row in view["missing"]], ["inferred", "inferred", "unknown"])
        self.assertEqual([(row["key"], row["kind"], row["value"]) for row in view["measurements"]],
                         [("co_ppm", "observed", 1.), ("h2s_ppm", "inferred", 3.)])

    def test_stale_incident_preserves_attention_and_causal_provenance(self):
        event = dict(decision_timestamp_ns=5, location=None, localization_reason="spatial_evidence_missing",
                     uncertainty=(), reasons=(),
                     evidence=[dict(sensor_id="rgb", detector="fire", modality="rgb", source_timestamp_ns=4,
                                    cached=True, model_score=.8, provenance={"model": "FireWatch"})])
        item = dict(latest_event=event, incident_id="track:1", track_id=1, kind="fire", semantic="fire",
                    severity="critical", state="stale", information_kind="observed", evidence_status="detector_supported",
                    last_seen_ns=5, reliability=.9, priority_score=20., stale_high_severity_attention=True,
                    track={"first_seen_ns": 3})
        assessment = dict(priority=dict(timestamp_ns=20, incidents=[item]))
        self.assertIsNone(project_incidents(assessment, 21))
        row = project_incidents(assessment, 20)["rows"][0]
        self.assertTrue(row["review"])
        self.assertEqual(row["state"], "stale")
        self.assertEqual(row["evidence"][0]["provenance"], {"model": "FireWatch"})
