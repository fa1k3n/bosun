"""A stand-in for the browsers' push services (#158), an HTTP server on 127.0.0.1, and the subscriptions' file that names
it: a subscription made on the page must be https, so a test writes the stand-in's address into the file itself."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SECRET = 'secret-device-7f3a9c'   # in each endpoint: it may stand in no log and no output


class PushService:
    """It keeps each request, and answers with the status it is given: one for all, or one for each path. hang: of a path,
    how many it answers before it answers no more; delay: seconds before each answer; seen: called with each path, before
    its answer."""

    def __init__(self, status=201, paths=None, headers=None, hang=None, delay=0, seen=None):
        got = self.got = []
        self.status, self.paths = status, paths or {}
        self.hang, self.delay, self.seen, self.over = hang or {}, delay, seen, threading.Event()
        me = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get('Content-Length') or 0)
                got.append({'path': self.path, 'body': self.rfile.read(n), 'headers': dict(self.headers.items())})
                if me.seen:
                    me.seen(self.path)
                if self.path in me.hang and sum(1 for g in got if g['path'] == self.path) > me.hang[self.path]:
                    me.over.wait(60)
                    return
                me.over.wait(me.delay)
                self.send_response(me.paths.get(self.path, me.status))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header('Content-Length', '0')
                self.end_headers()

            def do_GET(self):   # a redirect followed would come here
                got.append({'path': self.path, 'body': b'', 'headers': {}, 'get': True})
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass
        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.srv.server_address[1]}'
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def endpoint(self, name='phone'):
        return f'{self.url}/{SECRET}/{name}'

    def close(self):
        self.over.set()
        self.srv.shutdown()
        self.srv.server_close()


def subscribe(config, *endpoints):
    """The subscriptions' file of a config folder, holding these endpoints."""
    with open(os.path.join(config, 'push-subscriptions.json'), 'w') as f:
        json.dump({'subscriptions': [{'endpoint': e, 'added': 1796810400} for e in endpoints]}, f)


def no_cryptography(folder):
    """A folder for PYTHONPATH in which python3-cryptography cannot be imported, as where it is not installed."""
    d = os.path.join(folder, 'cryptography')
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, '__init__.py'), 'w') as f:
        f.write("raise ImportError('not installed')\n")
    return folder
