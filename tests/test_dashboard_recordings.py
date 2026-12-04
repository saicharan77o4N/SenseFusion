from contextlib import contextmanager
from http.client import HTTPConnection
from io import BytesIO
import threading
import unittest
from unittest.mock import patch

from dashboard.recordings import byte_range
from dashboard.server import DashboardHTTPServer


class RecordingRangeTests(unittest.TestCase):
    def setUp(self):
        self.server = DashboardHTTPServer(0)
        self.worker = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        self.worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.worker.join, 2)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path="/api/recording/fire/rgb", **headers):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=2)
        try:
            conn.request(method, path, headers=headers)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    @staticmethod
    @contextmanager
    def recording(_root, _config, _sensor):
        yield BytesIO(b"0123456789"), 10

    def test_ranges_and_head(self):
        with patch("dashboard.server.open_recording", self.recording):
            for header, expected in (("bytes=1-3", b"123"), ("bytes=7-", b"789"), ("bytes=-2", b"89")):
                status, headers, body = self.request("GET", Range=header)
                self.assertEqual((status, body), (206, expected))
                self.assertEqual(headers["Content-Type"], "video/mp4")
                self.assertEqual(headers["Accept-Ranges"], "bytes")
            self.assertEqual(self.request("GET", Range="bytes=90-")[1]["Content-Range"], "bytes */10")
            self.assertEqual(self.request("GET", Range="bytes=0-1,3-4")[0], 416)
            self.assertEqual(self.request("HEAD")[1]["Content-Length"], "10")
            self.assertEqual(self.request("GET")[2], b"0123456789")
        self.assertEqual(byte_range("bytes=5-20", 10), (5, 9))

    def test_no_arbitrary_files_and_cross_origin_blocked(self):
        with patch("dashboard.server.open_recording", self.recording):
            for path in ("/api/recording/fire/../gas", "/api/recording/fire/%2e%2e",
                         "/api/recording/fire/rgb?file=secret", "/api/recording/navigation/rgb"):
                self.assertEqual(self.request("GET", path)[0], 404)
            self.assertEqual(self.request("GET", Origin="http://other.test")[0], 403)
            self.assertEqual(self.request("GET", Host="other.test")[0], 403)

    def test_recording_delivery_does_not_block_mission_requests(self):
        started, release = threading.Event(), threading.Event()
        reply = []

        @contextmanager
        def slow(*_args):
            started.set()
            if not release.wait(2):
                raise FileNotFoundError()
            yield BytesIO(b"data"), 4

        with patch("dashboard.server.open_recording", slow):
            transfer = threading.Thread(target=lambda: reply.append(self.request("GET")))
            transfer.start()
            try:
                self.assertTrue(started.wait(2))
                self.assertEqual(self.request("GET", "/api/status")[0], 200)
            finally:
                release.set()
                transfer.join(3)
        self.assertEqual(reply[0][2], b"data")

    def test_mission_work_does_not_block_native_media(self):
        started, release = threading.Event(), threading.Event()
        def busy():
            started.set()
            release.wait(2)
        analysis = threading.Thread(target=self.server.mission_call, args=(busy,))
        analysis.start()
        try:
            self.assertTrue(started.wait(2))
            with patch("dashboard.server.open_recording", self.recording):
                self.assertEqual(self.request("GET", Range="bytes=0-1")[2], b"01")
        finally:
            release.set()
            analysis.join(3)
