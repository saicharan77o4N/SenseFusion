import unittest

from dashboard.overlays import frame_overlays


class DashboardOverlayTests(unittest.TestCase):
    def setUp(self):
        self.frame = dict(sensor_id="rgb", frame_index=2, source_timestamp_seconds=1.25,
                          aligned_timestamp_ns=1_250_000_000, content_revision="nominal")
        self.detection = dict(sensor_id="rgb", timestamp_seconds=1.25, label="person",
                              bbox_xyxy=(1, 2, 10, 20), confidence=.8)
        self.component = dict(status="success", source_timestamp_seconds=1.25,
                              measurement_id="rgb|2|1.25", content_revision="nominal",
                              detections=[self.detection])
        self.observation = dict(frames={"rgb": self.frame.copy()}, perception={"person": self.component})

    def project(self, *later):
        return frame_overlays({"observations": [self.observation, *later]}, "rgb", self.frame)[0]

    def test_exact_detection_and_explicit_empty(self):
        self.assertEqual(self.project()["boxes"][0]["confidence"], .8)
        self.component["detections"] = []
        self.assertEqual(self.project(), {"model": "person", "state": "observed", "boxes": []})

    def test_stale_future_wrong_revision_and_wrong_sensor_are_withheld(self):
        for stamp in (1., 2.):
            self.component["source_timestamp_seconds"] = stamp
            self.assertEqual(self.project()["boxes"], [])
        self.component["source_timestamp_seconds"] = 1.25
        self.detection["sensor_id"] = "other"
        self.assertEqual(self.project()["boxes"], [])
        self.detection["sensor_id"] = "rgb"
        self.component["content_revision"] = "frozen"
        self.assertEqual(self.project()["boxes"], [])
        self.component["status"] = "stale"
        self.assertEqual(self.project()["state"], "stale")
        self.assertEqual(self.project({"frames": {"rgb": None}})["state"], "unavailable")

    def test_thermal_uses_aligned_component_time_and_raw_evidence_time(self):
        frame = dict(self.frame, sensor_id="thermal", aligned_timestamp_ns=1_350_000_000)
        component = dict(status="success", source_timestamp_seconds=1.35, measurement_id="thermal|2|1.25",
                         content_revision="nominal", evidence_sensor_id="thermal", evidence_timestamp_seconds=1.25,
                         candidates=[{"bbox_xyxy": (10, 10, 20, 20)}])
        current = {"observations": [{"frames": {"thermal": frame}, "perception": {"thermal": component}}]}
        row = frame_overlays(current, "thermal", frame)[0]
        self.assertEqual(row["state"], "observed")
        self.assertIsNone(row["boxes"][0]["confidence"])
        component["evidence_timestamp_seconds"] = 1.35
        self.assertEqual(frame_overlays(current, "thermal", frame)[0]["state"], "unavailable")
