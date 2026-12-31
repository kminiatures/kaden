"""
家の中だけで使う画面のサーバー。登録したボタンだけを受け付ける。
ほかのサイトのページから押されないように、Host・Origin・X-Kaden ヘッダーを確かめる。
"""
import ipaddress
import json
import re
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .app import App, for_home
from .errors import KadenError

WEB = Path(__file__).resolve().parent.parent / 'web'
FILES = {'/': ('index.html', 'text/html; charset=utf-8'), '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
         '/style.css': ('style.css', 'text/css; charset=utf-8'), '/manifest.webmanifest': ('manifest.webmanifest', 'application/manifest+json'),
         '/icon-180.png': ('icon-180.png', 'image/png'), '/icon-512.png': ('icon-512.png', 'image/png')}
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
STATUS = {'busy': 409, 'changed': 409, 'no_button': 404}


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version, timeout = 'kaden', '', 20

    def reply(self, status, body, kind='application/json; charset=utf-8'):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        for k, v in {'Content-Type': kind, 'Content-Length': str(len(body)), 'Cache-Control': 'no-store', 'Content-Security-Policy': CSP,
                     'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY'}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def fail(self, status, code, message):
        self.close_connection = True
        self.reply(status, {'ok': False, 'error': {'code': code, 'message': message}})

    def host_ok(self):
        ip = ipaddress.ip_address(self.client_address[0])
        if not any(ip in ipaddress.ip_network(n) for n in self.server.app.config['clients']):
            self.fail(403, 'bad_client', '家の Wi-Fi の中だけで使えます')
            return False
        if self.headers.get('Host') in self.server.app.config['hosts']:
            return True
        self.fail(403, 'bad_host', 'この名前では開けない')
        return False

    def do_GET(self):
        if not self.host_ok():
            return
        if self.path == '/api/state':
            try:
                self.reply(200, self.server.app.view())
            except KadenError as e:
                print(f'状態を出せない: {e.code} {e.message}', flush=True)
                self.fail(500, e.code, for_home(e.code))
        elif self.path in FILES:
            name, kind = FILES[self.path]
            self.reply(200, (WEB / name).read_bytes(), kind)
        else:
            self.fail(404, 'not_found', 'ない')

    def do_POST(self):
        if not self.host_ok():
            return
        h = self.headers
        if h.get('Origin') != f"http://{h['Host']}" or h.get('X-Kaden') != '1' or h.get('Content-Type') != 'application/json':
            return self.fail(403, 'bad_origin', 'この画面からだけ操作できる')
        if self.path != '/api/press':
            return self.fail(404, 'not_found', 'ない')
        n = h.get('Content-Length', '')
        if not n.isascii() or not n.isdigit() or int(n) > 1000:
            return self.fail(400, 'bad_request', '要求の形が違う')
        try:
            d = json.loads(self.rfile.read(int(n)))
            button, press, expect = d['button'], d['press'], d['expect']
            if not all(isinstance(x, str) for x in (button, press, expect)) or not re.fullmatch(r'[0-9a-f]{32}', press):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return self.fail(400, 'bad_request', '要求の形が違う')
        try:
            r = self.server.app.press(button, press, expect)
        except KadenError as e:
            print(f'{button[:20]!r} を断った: {e.code} {e.message}', flush=True)
            return self.fail(STATUS.get(e.code, 500), e.code, for_home(e.code))
        self.reply(200 if r['ok'] else 502, r)


    def log_request(self, code='-', size='-'):
        # 何台もが数秒おきに読むので、うまくいった読み取りは記録しない
        if self.command != 'GET' or code != 200:
            super().log_request(code, size)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        # PC の起動の直後、アドレスがまだ付いていなくても待ち受けられるようにする（IP_FREEBIND）
        self.socket.setsockopt(socket.SOL_IP, 15, 1)
        super().server_bind()


def serve(app, address):
    s = Server(address, Handler)
    s.app = app
    return s


def main():
    try:
        app = App()
    except KadenError as e:
        sys.exit(f'エラー: {e.message}')
    servers = [serve(app, (a, app.config['port'])) for a in app.config['listen']]
    print(f"待ち受け {'・'.join(app.config['listen'])} の {app.config['port']}", flush=True)
    for s in servers[1:]:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    servers[0].serve_forever()


if __name__ == '__main__':
    main()
