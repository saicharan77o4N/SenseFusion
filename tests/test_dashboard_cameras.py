import http.client
import threading
import unittest

import cv2
import numpy as np

from dashboard.cameras import CameraCache, CameraSettings
from dashboard.server import DashboardHTTPServer
from dashboard.service import DashboardService
from src.acquisition.video_sensor import SensorFrame
from src.rescue import MissionIdentity
from src.runtime import MissionDefinition, MissionMode, MissionRuntime, PlaybackController, RecordedFireSource
from tests.test_recorded_fire_source import Sequence, observation


class CameraCacheTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.cache = CameraCache(CameraSettings(12, 10, 70), clock=lambda: self.now)
        self.mission = MissionIdentity("fire", "clock", False)

    def project(self, ns, *, frame_index=1, aligned=None, revision="", encode=True, overlays=None):
        frame = SensorFrame("rgb", frame_index, ns / 1e9, np.full((40, 60, 3), 124, dtype=np.uint8), revision)
        rows = self.cache.project(self.mission, ns, (("rgb", frame, ns if aligned is None else aligned),),
                                  encode=encode, overlays=overlays)
        return rows["feeds"]["rgb"]

    def test_dimensions_rate_and_cached_identity(self):
        first = self.project(0)
        metadata = first["frame"]
        jpeg = self.cache.image("rgb", metadata["token"], self.mission, 0)
        decoded = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(decoded.shape[:2], (8, 12))
        self.assertEqual((metadata["original_width"], metadata["original_height"]), (60, 40))
        self.now = 199_999_999
        second = self.project(100_000_000, frame_index=2)
        self.assertEqual(second, {"status": "cached", "frame": metadata})
        self.assertEqual(self.cache.refresh_after_ns, 1)
        self.assertIsNone(self.cache.image("rgb", metadata["token"], self.mission, 0))
        self.now += 1
        next_frame = self.project(110_000_000, frame_index=3)
        self.assertEqual(next_frame["status"], "current")
        self.assertNotEqual(next_frame["frame"]["token"], metadata["token"])

    def test_superseded_token_expires_and_is_revoked_by_blackout(self):
        first = self.project(0)["frame"]["token"]
        self.now = 200_000_000
        second = self.project(100_000_000, frame_index=2)["frame"]["token"]
        self.assertIsNotNone(self.cache.image("rgb", first, self.mission, 100_000_000))
        self.now = 700_000_000
        self.assertIsNone(self.cache.image("rgb", first, self.mission, 100_000_000))
        third = self.project(200_000_000, frame_index=3)["frame"]["token"]
        self.assertIsNotNone(self.cache.image("rgb", second, self.mission, 200_000_000))
        self.project(250_000_000, revision="|rgb:blackout:1")
        for token in (second, third):
            self.assertIsNone(self.cache.image("rgb", token, self.mission, 250_000_000))

    def test_failure_and_stale_frames_invalidate_previous_images(self):
        first = self.project(0)["frame"]
        for revision, aligned, expected in [
            ("|rgb:blackout:1", 600_000_000, "blackout"),
            ("|rgb:frozen:2", 600_000_000, "stale"),
            ("", 1, "stale"),
            ("", 600_000_001, "unavailable"),
        ]:
            with self.subTest(revision=revision, aligned=aligned):
                row = self.project(600_000_000, revision=revision, aligned=aligned)
                self.assertEqual(row["status"], expected)
                self.assertIsNone(self.cache.image("rgb", first["token"], self.mission, 600_000_000))

    def test_source_revision_change_cannot_return_cached_pixels(self):
        first = self.project(0)["frame"]
        row = self.project(50_000_000, revision="|rgb:blur:1")
        self.assertEqual(row["status"], "unavailable")
        self.assertIsNone(self.cache.image("rgb", first["token"], self.mission, 50_000_000))

    def test_detection_frame_waits_for_the_jpeg_slot_and_keeps_its_identity(self):
        def overlays(name, metadata):
            return [{"boxes": ["test detection"]}] if metadata["frame_index"] == 2 else []

        self.project(0)
        self.now = 100_000_000
        self.assertEqual(self.project(100_000_000, frame_index=2, overlays=overlays)["status"], "cached")
        self.now = 200_000_000
        picked = self.project(200_000_000, frame_index=3, overlays=overlays)
        self.assertEqual(picked["status"], "cached")
        self.assertEqual(picked["frame"]["frame_index"], 2)
        self.assertTrue(picked["frame"]["overlays"])

    def test_blackout_revokes_pending_detection_frame(self):
        self.project(0)
        self.now = 100_000_000
        self.project(100_000_000, frame_index=2, overlays=lambda *_: [{"boxes": ["test detection"]}])
        self.project(120_000_000, revision="|rgb:blackout:1")
        self.now = 200_000_000
        restored = self.project(200_000_000, frame_index=3, overlays=lambda *_: [])
        self.assertEqual(restored["frame"]["frame_index"], 3)
        self.assertEqual(restored["frame"]["overlays"], [])


class CameraPublicationTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        def factory(key):
            def source(mission):
                inputs = [observation(1.0, 1), observation(1.1, 2), observation(1.2, 3)]
                thermal = inputs[0].fused.perception.mission.environment.video.frames["thermal"]
                thermal.timestamp_seconds = .97
                return RecordedFireSource(mission, Sequence(inputs), provenance="fixture",
                                          include_video=key == "fire", thermal_offset=.01)
            mode = MissionMode.RECORDED_PERCEPTION if key == "fire" else MissionMode.RECORDED_NAVIGATION
            return PlaybackController(MissionRuntime(MissionDefinition(key, mode), source), clock=lambda: self.now)
        self.service = DashboardService(factory)
        self.service.cameras.clock = lambda: self.now
        self.addCleanup(self.service.close)

    def command(self, action, **fields):
        return self.service.execute({"action": action, **fields}, cameras=True)

    def test_staged_frames_cannot_replace_published_pixels_even_during_pause(self):
        start = self.command("start", mission="fire")
        self.assertEqual(start["playback"]["runtime"]["recording_alignment"]["thermal_offset_seconds"], .01)
        self.assertIsNone(start["cameras"])
        first = self.command("poll")["cameras"]
        token = first["feeds"]["rgb"]["frame"]["token"]
        self.assertEqual(first["feeds"]["thermal"]["frame"]["aligned_timestamp_ns"], "980000000")
        self.assertEqual(first["feeds"]["thermal"]["frame"]["source_timestamp_ns"], "970000000")
        self.assertEqual(self.command("poll")["cameras"], first)
        self.assertEqual(self.command("pause")["cameras"], first)
        self.now = 200_000_000
        stepped = self.command("step")["cameras"]
        self.assertEqual(stepped["feeds"]["rgb"]["frame"]["frame_index"], 2)
        self.assertEqual(stepped["decision_timestamp_ns"], "1100000000")
        self.assertIsNotNone(self.service.camera_image("rgb", token))

    def test_compact_visualization_cannot_see_staged_or_terminal_evidence(self):
        def command(action, **fields):
            return self.service.execute({"action": action, **fields}, compact=True, visualization=True)
        self.assertIsNone(command("start", mission="fire")["visualization"])
        first = command("poll")
        self.assertEqual(first["playback"]["runtime"]["current"], {})
        self.assertEqual(first["visualization"]["decision_timestamp_ns"], "1000000000")
        self.assertEqual(command("poll")["visualization"], first["visualization"])
        self.assertNotIn("visualization", self.service.status(compact=True))
        self.assertTrue(self.service.status()["playback"]["runtime"]["current"]["observations"])
        self.assertIsNone(command("stop")["visualization"])

    def test_restart_mission_switch_and_completion_clear_media(self):
        first = self.command("start", mission="fire", paused=True)
        metadata = self.command("step")["cameras"]
        token = metadata["feeds"]["rgb"]["frame"]["token"]
        restarted = self.command("restart", paused=True)
        self.assertIsNone(restarted["cameras"])
        self.assertIsNone(self.service.camera_image("rgb", token))
        self.assertNotEqual(first["playback"]["runtime"]["mission"], restarted["playback"]["runtime"]["mission"])
        for _ in range(3):
            tick = self.command("step")
        token = tick["cameras"]["feeds"]["rgb"]["frame"]["token"]
        self.assertIsNone(self.command("step")["cameras"])
        self.assertIsNone(self.service.camera_image("rgb", token))
        self.command("start", mission="navigation", paused=True)
        self.assertIsNone(self.command("step")["cameras"])

    def test_last_member_of_timestamp_tie_can_withhold_an_earlier_frame(self):
        first, later = observation(1., 1), observation(1., 2)
        later.fused.perception.mission.environment.video.frames["rgb"] = None
        runtime = MissionRuntime(MissionDefinition("fire", MissionMode.RECORDED_PERCEPTION),
                                 lambda m: RecordedFireSource(m, Sequence([first, later]),
                                                              provenance="fixture", include_video=True))
        player = PlaybackController(runtime)
        self.addCleanup(player.stop)
        player.start(paused=True)
        player.step()
        self.assertEqual([name for name, _, _ in player.published_video()[2]], ["thermal"])

    def test_media_endpoint_checks_identity_host_origin_and_route(self):
        self.command("start", mission="fire", paused=True)
        bundle = self.command("step")["cameras"]
        token = bundle["feeds"]["rgb"]["frame"]["token"]
        server = DashboardHTTPServer(0, self.service)
        runner = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        runner.start()
        self.addCleanup(server.server_close)
        self.addCleanup(runner.join, 2)
        self.addCleanup(server.shutdown)

        def get(path, headers=None):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            try:
                conn.request("GET", path, headers=headers or {})
                res = conn.getresponse()
                return res.status, res.getheader("Content-Type"), res.getheader("Cache-Control"), res.read()
            finally:
                conn.close()

        rgb = f"/api/camera/rgb?frame={token}"
        status, mime, cache, body = get(rgb, {"Sec-Fetch-Site": "same-origin"})
        self.assertEqual((status, mime, cache), (200, "image/jpeg", "no-store"))
        self.assertTrue(body.startswith(b"\xff\xd8"))
        for headers in ({"Origin": "http://other.test"}, {"Host": "other.test"}, {"Sec-Fetch-Site": "same-site"}):
            self.assertEqual(get(rgb, headers)[0], 403)
        self.assertEqual(get(rgb.replace("/rgb", "/thermal"))[0], 404)
        self.assertEqual(get(rgb + "&path=C:/Windows")[0], 404)
        self.assertEqual(get(rgb.replace("/rgb", "/../rgb"))[0], 404)
