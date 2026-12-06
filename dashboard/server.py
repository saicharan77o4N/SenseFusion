"""Run with python -m dashboard.server. Local single-user HTTP server."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
from threading import BoundedSemaphore
from urllib.parse import parse_qs, unquote
from .cameras import CameraSettings
from .initialization import Initialization
from .recordings import IGNITE_RGB_URL, RECORDING_URL, byte_range, open_ignite_rgb, open_recording
from .service import DashboardService, FIRE_CONFIG, ROOT, open_player

STATIC = Path(__file__).resolve().parent/'static'
FRONTEND = Path(__file__).resolve().parent/'frontend'/'dist'
HTML = 'text/html; charset=utf-8'
FILES = {'/': ('index.html',HTML), '/classic': ('index.html',HTML),
         '/style.css': ('style.css','text/css; charset=utf-8'),
         '/app.js': ('app.js','text/javascript; charset=utf-8')}
BUILT_ASSET = re.compile(r'/assets/([A-Za-z0-9_-]+-[A-Za-z0-9_-]+\.(js|css))')
ASSET_MIME = {'js': 'text/javascript; charset=utf-8', 'css': 'text/css; charset=utf-8'}
CAMERA_REQUEST = re.compile(r'/api/camera/(rgb|thermal)\?frame=([a-f0-9]{32})')
IMPORT_SLOT = BoundedSemaphore(1)


def static_file(path):
    if path == '/' and (FRONTEND/'index.html').is_file():
        index = (FRONTEND/'index.html').resolve()
        if index.parent == FRONTEND:
            return index, HTML
    if path in FILES:
        name, mime = FILES[path]
        return STATIC/name, mime
    match = BUILT_ASSET.fullmatch(path)
    if match:
        assets = FRONTEND/'assets'
        asset = (assets/match[1]).resolve()
        if asset.parent == assets and asset.is_file():
            return asset, ASSET_MIME[match[2]]
    return None


class DashboardHTTPServer(ThreadingHTTPServer):
    def __init__(self, port=8765, service=None):
        self.service = service if service is not None else DashboardService()
        super().__init__(('127.0.0.1',port), Handler)
        self.runtime = ThreadPoolExecutor(max_workers=1, thread_name_prefix='mission-owner')
        self.recording_slots = BoundedSemaphore(4)
        self.initialization = Initialization()

    def mission_call(self, operation, *args, **kwargs):
        return self.runtime.submit(operation, *args, **kwargs).result()

    def available_call(self, operation, *args, **kwargs):
        # Admission and enqueue are atomic with accepting an initialization.
        with self.initialization.lock:
            ticket = self.initialization.ticket
            if ticket and ticket['state'] == 'loading':
                raise RuntimeError('Mission initialization is in progress')
            work = self.runtime.submit(operation, *args, **kwargs)
        return work.result()

    def server_close(self):
        super().server_close()
        if hasattr(self, 'runtime'):
            self.runtime.shutdown()

    @property
    def authority(self):
        return f'127.0.0.1:{self.server_port}'


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, *args):
        pass  # Avoid logging each playback poll.

    def _send(self, status, data, content_type):
        self.send_response(status)
        self.send_header('Content-Type',content_type)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header('Referrer-Policy','no-referrer')
        if content_type == 'image/jpeg':
            self.send_header('Cross-Origin-Resource-Policy','same-origin')
        try:
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _json(self,status,value):
        self._send(status,json.dumps(value,allow_nan=False,separators=(',',':')).encode('utf-8'),
                   'application/json; charset=utf-8')

    def _error(self,status,message):
        self._json(status,{'error':message})

    def _host(self):
        if self.headers.get('Host') != self.server.authority:
            self._error(403,'Use the loopback dashboard address printed at startup')
            return False
        return True

    def do_GET(self):
        if not self._host(): return
        path = self.path.partition('?')[0]
        static = static_file(path)
        if static is not None:
            file, mime = static
            self._send(200,file.read_bytes(),mime)
        elif path == '/api/missions':
            self._json(200, {'missions': self.server.service.catalog()})
        elif path == '/api/status':
            kwargs = self._presentation_options()
            self._read_owner(self.server.service.status, cameras=self._wants_cameras(), **kwargs)
        elif path == '/api/initialization':
            self._json(200, {'initialization': self.server.initialization.status()})
        elif path == '/api/sensor-actions':
            self._read_owner(self.server.service.sensor_action_history)
        elif path == '/api/incident-page':
            self._incident_page()
        elif self.path == IGNITE_RGB_URL:
            self._recording('rgb', ignite=True)
        elif (recording := RECORDING_URL.fullmatch(self.path)) is not None:
            self._recording(recording[1])
        elif (camera := CAMERA_REQUEST.fullmatch(self.path)) is not None:
            if not self._same_origin_media(): return
            jpeg = self.server.mission_call(self.server.service.camera_image,*camera.groups())
            if jpeg is None:
                self._error(404, 'Frame is no longer available')
            else:
                self._send(200, jpeg, 'image/jpeg')
        else:
            self._error(404,'Unknown endpoint')

    def do_HEAD(self):
        if not self._host(): return
        if self.path == IGNITE_RGB_URL:
            self._recording('rgb', ignite=True, head=True)
        elif (recording := RECORDING_URL.fullmatch(self.path)) is not None:
            self._recording(recording[1], head=True)
        else:
            self._error(404, 'Unknown recording')

    def _read_owner(self, operation, **options):
        try:
            self._json(200, self.server.available_call(operation, **options))
        except RuntimeError as exc:
            self._error(409, str(exc))

    def _incident_page(self):
        try:
            query = self.path.partition('?')[2]
            fields = parse_qs(query, max_num_fields=4, strict_parsing=True)
            if set(fields) != {'clock_id', 'timestamp', 'revision', 'offset'} or any(len(v) != 1 for v in fields.values()):
                raise ValueError('Expected a clock, timestamp, revision and offset')
            clock_id = fields['clock_id'][0]
            tokens = [fields[key][0] for key in ('timestamp', 'revision', 'offset')]
            if len(clock_id) > 100 or any(not re.fullmatch(r'[0-9]{1,24}', token) for token in tokens):
                raise ValueError('Invalid incident page parameters')
            timestamp, revision, offset = map(int, tokens)
            if not 24 <= offset <= 1024 or offset % 24:
                raise ValueError('Invalid incident page offset')
        except ValueError as exc:
            self._error(400, str(exc))
            return
        self._read_owner(self.server.service.incident_page, clock_id=clock_id, timestamp=timestamp,
                         revision=revision, offset=offset)

    def _same_origin_media(self):
        if (self.headers.get('Origin') not in (None, 'http://'+self.server.authority)
                or self.headers.get('Sec-Fetch-Site') not in (None, 'same-origin', 'none')):
            self._error(403, 'Same-origin media access required')
            return False
        return True

    def _recording(self, camera, *, head=False, ignite=False):
        if not self._same_origin_media(): return
        if not self.server.recording_slots.acquire(blocking=False):
            self._error(503, 'Recording delivery busy')
            return
        try:
            with (open_ignite_rgb() if ignite else open_recording(ROOT, FIRE_CONFIG, camera)) as (file, size):
                self._send_recording(file, size, head=head)
        except (FileNotFoundError, ValueError):
            self._error(404, 'Recording unavailable')
        finally:
            self.server.recording_slots.release()

    def _send_recording(self, file, size, *, head):
        ranges = self.headers.get_all('Range', [])
        try:
            if len(ranges) > 1:
                raise ValueError('Multiple ranges unsupported')
            start, end = byte_range(ranges[0] if ranges else None, size)
        except ValueError:
            self.send_response(416)
            self.send_header('Content-Range', f'bytes */{size}')
            self.send_header('Content-Length','0')
            self.end_headers()
            return
        count = end - start + 1
        self.send_response(206 if ranges else 200)
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Type','video/mp4')
        self.send_header('Content-Length', str(count))
        self.send_header('Cache-Control','private, no-store')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.send_header('X-Content-Type-Options','nosniff')
        if ranges:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.end_headers()
        if head:
            return
        try:
            file.seek(start)
            while count:
                data = file.read(min(count, 64 * 1024))
                if not data:
                    break
                self.wfile.write(data)
                count -= len(data)
        except OSError:
            pass  # Browsers routinely close media requests when seeking or stopping.

    def do_POST(self):
        if not self._host(): return
        if self.path not in ('/api/command', '/api/import'):
            self._error(404,'Unknown endpoint'); return
        # A hostile site cannot send a same-origin custom-header JSON command.
        if (self.headers.get('Origin') != 'http://'+self.server.authority or
            self.headers.get('X-SenseFusion-Command') != '1'):
            self._error(403,'Same-origin dashboard command required'); return
        if self.path == '/api/import':
            if self.headers.get_content_type() != 'video/mp4':
                self._error(415, 'Choose an MP4 recording'); return
            if not IMPORT_SLOT.acquire(blocking=False):
                self._error(409, 'Another import is being validated'); return
            try:
                from src.runtime.imported_rgb import import_rgb
                self.connection.settimeout(30)
                name = unquote(self.headers.get('X-SenseFusion-Mission-Name', ''), errors='strict')
                imported = import_rgb(name, self.rfile, int(self.headers.get('Content-Length', '-1')))
                self._json(201, {'mission': {**imported, 'duration_ns': str(imported['duration_ns'])}})
            except (ValueError, OSError) as exc:
                self._error(400, str(exc))
            finally:
                IMPORT_SLOT.release()
            return
        if self.headers.get_content_type() != 'application/json':
            self._error(415,'Expected application/json'); return
        try:
            length = int(self.headers.get('Content-Length','-1'))
            if not 0 < length <= 4096:
                self._error(413,'Command length outside limits'); return
            command=json.loads(self.rfile.read(length))
            if self.headers.get('X-SenseFusion-Initialization'):
                ticket = self.server.initialization.submit(self.server.runtime, self.server.service,
                    self.headers['X-SenseFusion-Initialization'], self.headers.get('X-SenseFusion-Clock'), command)
                self._json(202, {'initialization': ticket})
                return
            kwargs = self._presentation_options()
            self._json(200,self.server.available_call(self.server.service.execute,command,cameras=self._wants_cameras(), **kwargs))
        except (ValueError,TypeError) as exc:
            self._error(400,str(exc))
        except RuntimeError as exc:
            self._error(409,str(exc))
        except Exception as exc:
            self._error(500,f'{type(exc).__name__}: {exc}')

    def _wants_cameras(self):
        return self.headers.get('X-SenseFusion-Cameras') == '1'

    def _wants_compact(self):
        return self.headers.get('X-SenseFusion-Telemetry') == 'compact'

    def _presentation_options(self):
        options = {"compact": True} if self._wants_compact() else {}
        if options and self.headers.get('X-SenseFusion-Visualization') == '1':
            options["visualization"] = True
        return options


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--camera-width',type=int,default=640)
    parser.add_argument('--camera-height',type=int,default=480)
    parser.add_argument('--camera-quality',type=int,default=75)
    parser.add_argument('--camera-fps',type=int,default=5)
    parser.add_argument('--firewatch-backend', choices=('opencv_cpu','ort_cpu','ort_cuda'), default='opencv_cpu')
    parser.add_argument('--optimized-playback', action='store_true')
    parser.add_argument('--simulation-navigation-profile', choices=('baseline', 'dense_plane'), default='dense_plane')
    parser.add_argument('--opencv-threads', type=int)
    args=parser.parse_args(argv)
    try:
        settings = CameraSettings(args.camera_width, args.camera_height, args.camera_quality, args.camera_fps)
    except ValueError as exc:
        parser.error(str(exc))
    if args.opencv_threads is not None:
        if args.opencv_threads < 1:
            parser.error('--opencv-threads must be positive')
        import cv2
        cv2.setNumThreads(args.opencv_threads)
    factory = partial(open_player, firewatch_backend=args.firewatch_backend, optimized_playback=args.optimized_playback,
                      simulation_navigation_profile=args.simulation_navigation_profile)
    server=DashboardHTTPServer(args.port, DashboardService(factory, camera_settings=settings))
    print(f'SenseFusion dashboard: http://{server.authority}',flush=True)
    print('Local prototype only. Press Ctrl+C to stop.',flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try: server.mission_call(server.service.close)
        finally: server.server_close()


if __name__=='__main__':
    main()
