"""Serve bounded JSON requests and static HTML on the loopback interface."""
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import socket
from urllib.parse import urlsplit

from wiretide.application import Workbench
from wiretide.contracts import MAX_BODY, InputError
from wiretide.examples import (ADMISSION_SAMPLES, SAMPLES, load_admission_sample,
                               load_sample)
from wiretide.exchange.codec import decode, encode

ASSETS = Path(__file__).resolve().parent / 'assets'
FILES = {'/': ('index.html', 'text/html'), '/desk.css': ('desk.css', 'text/css'),
         '/desk.js': ('desk.js', 'text/javascript')}
POST = {'replay', 'trace', 'ports', 'gate', 'compare', 'seal', 'verify',
        'admit', 'admission'}


class Server(ThreadingHTTPServer):
    def __init__(self, port, archive):
        self.workbench = Workbench(archive)
        super().__init__(('127.0.0.1', port), Handler)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(10)
        return connection, address


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._handle(self._get)

    def do_POST(self):
        self._handle(self._post)

    def _handle(self, endpoint):
        try:
            host = self.headers.get('Host', '').lower()
            port = self.server.server_port
            if host not in {f'127.0.0.1:{port}', f'localhost:{port}', '127.0.0.1', 'localhost'}:
                self._json(403, {'error': '请从环回地址访问工作区'})
                return
            endpoint(urlsplit(self.path).path)
        except (InputError, ValueError, RecursionError) as exc:
            self._json(400, {'error': str(exc)})
        except LookupError as exc:
            self._json(404, {'error': str(exc)})
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            pass
        except OSError:
            logging.exception('HTTP operation failed')
            self._json(500, {'error': '无法完成文件操作'})

    def _get(self, path):
        if path in FILES:
            name, content_type = FILES[path]
            self._bytes(200, (ASSETS / name).read_bytes(), content_type + '; charset=utf-8')
        elif path == '/api/samples':
            self._json(200, SAMPLES)
        elif path.startswith('/api/sample/'):
            self._json(200, load_sample(path.removeprefix('/api/sample/')))
        elif path == '/api/admission-samples':
            self._json(200, ADMISSION_SAMPLES)
        elif path.startswith('/api/admission-sample/'):
            name = path.removeprefix('/api/admission-sample/')
            self._json(200, load_admission_sample(name))
        elif path.startswith('/api/archive/'):
            key = path.removeprefix('/api/archive/')
            self._bytes(200, encode(self.server.workbench.archive.get(key)), 'application/json',
                        f'attachment; filename="wiretide-{key}.json"')
        else:
            self._json(404, {'error': '未找到该路径'})

    def _post(self, path):
        operation = path.removeprefix('/api/') if path.startswith('/api/') else ''
        if operation not in POST:
            self._json(404, {'error': '未找到该路径'})
            return
        origin = self.headers.get('Origin')
        if origin and origin != f'http://{self.headers["Host"]}':
            self._json(403, {'error': '仅接受工作区同源请求'})
            return
        if self.headers.get_content_type() != 'application/json':
            self._json(415, {'error': '请提交 application/json'})
            return
        length = int(self.headers.get('Content-Length', '0'))
        if not 1 <= length <= MAX_BODY:
            self._json(413, {'error': '请求体大小超出范围'})
            return
        value = decode(self.rfile.read(length))
        self._json(200, getattr(self.server.workbench, operation)(value))

    def _json(self, status, value):
        self._bytes(status, encode(value), 'application/json')

    def _bytes(self, status, body, media, disposition=None):
        self.send_response(status)
        self.send_header('Content-Type', media)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; object-src 'none'; frame-ancestors 'none'")
        if disposition:
            self.send_header('Content-Disposition', disposition)
        self.end_headers()
        self.wfile.write(body)
