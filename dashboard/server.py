"""Run with python -m dashboard.server. Local single-user HTTP server."""
import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import re
from .service import DashboardService

STATIC = Path(__file__).resolve().parent/'static'
FRONTEND = Path(__file__).resolve().parent/'frontend'/'dist'
HTML = 'text/html; charset=utf-8'
FILES = {'/': ('index.html',HTML), '/classic': ('index.html',HTML),
         '/style.css': ('style.css','text/css; charset=utf-8'),
         '/app.js': ('app.js','text/javascript; charset=utf-8')}
BUILT_ASSET = re.compile(r'/assets/([A-Za-z0-9_-]+-[A-Za-z0-9_-]+\.(js|css))')
ASSET_MIME = {'js': 'text/javascript; charset=utf-8', 'css': 'text/css; charset=utf-8'}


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


class DashboardHTTPServer(HTTPServer):
    def __init__(self, port=8765, service=None):
        self.service = service if service is not None else DashboardService()
        super().__init__(('127.0.0.1',port), Handler)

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
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError,ConnectionResetError):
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
            self._json(200,{'missions':self.server.service.catalog()})
        elif path == '/api/status':
            self._json(200,self.server.service.status())
        else:
            self._error(404,'Unknown endpoint')

    def do_POST(self):
        if not self._host(): return
        if self.path != '/api/command':
            self._error(404,'Unknown endpoint'); return
        # A hostile site cannot send a same-origin custom-header JSON command.
        if (self.headers.get('Origin') != 'http://'+self.server.authority or
            self.headers.get('X-SenseFusion-Command') != '1'):
            self._error(403,'Same-origin dashboard command required'); return
        if self.headers.get_content_type() != 'application/json':
            self._error(415,'Expected application/json'); return
        try:
            length = int(self.headers.get('Content-Length','-1'))
            if not 0 < length <= 4096:
                self._error(413,'Command length outside limits'); return
            command=json.loads(self.rfile.read(length))
            self._json(200,self.server.service.execute(command))
        except (ValueError,TypeError) as exc:
            self._error(400,str(exc))
        except RuntimeError as exc:
            self._error(409,str(exc))
        except Exception as exc:
            self._error(500,f'{type(exc).__name__}: {exc}')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=8765)
    args=parser.parse_args()
    server=DashboardHTTPServer(args.port)
    print(f'SenseFusion dashboard: http://{server.authority}',flush=True)
    print('Local prototype only. Press Ctrl+C to stop.',flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try: server.service.close()
        finally: server.server_close()


if __name__=='__main__':
    main()
