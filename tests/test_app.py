"""画面のボタンとサーバー。実機にはつながない（にせの Remo）"""
import http.client, json, shutil, tempfile, threading, unittest
from datetime import datetime
from pathlib import Path

from kaden import ir
from kaden.app import App
from kaden.core import Kaden
from kaden.errors import KadenError
from kaden.web import serve
from tests.test_kaden import FIX, FakeRemo


class Base(unittest.TestCase):
    month = 12
    def setUp(self):
        self.t = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.t)
        (self.t / 'signals').mkdir(); shutil.copy(FIX / 'tv-volume-up.json', self.t / 'signals/tv-volume_up.json')
        for f in ('app.json', 'devices.json'): shutil.copy(FIX / f, self.t / f)
        self.remo = FakeRemo(); self.n = 0
        self.app = App(lambda: Kaden(self.t, self.t / 'state', lambda n, ip: self.remo), lambda: datetime(2027, self.month, 15), lambda s: None)
    def note(self, id): return next(b['note'] for p in self.app.view()['panels'] for b in p['buttons'] if b['id'] == id)
    def press(self, id):
        self.n += 1; n = len(self.remo.sent); r = self.app.press(id, f'{self.n:032x}', self.note(id))
        return r, [ir.hexs(ir.decode(s)[0]) for s in self.remo.sent[n:]]
    def ac(self): return {k: v for k, v in json.loads((self.t / 'state/state.json').read_text())['devices']['aircon'].items() if k != 'sent_at'}


class Winter(Base):
    def test_寒いは暖房25で起動しもう一度で1度上げる(self):
        self.assertEqual((self.note('cold'), self.note('hot')), ('暖房 25℃', '停止中'))
        self.assertEqual(self.press('cold')[1], ['23 CB 26 01 00 20 48 09 20 C8 00 00 00 40 14 04 3C 02'])
        self.assertEqual(self.note('cold'), '暖房 26℃'); self.press('cold'); self.assertEqual(self.ac(), {'power': True, 'mode': 'heat', 'temp': 26, 'fan': 'auto'})
    def test_暑いは1度下げて止めない(self):
        self.press('cold'); self.assertEqual(self.note('hot'), '暖房 24℃')
        self.assertEqual(self.press('hot')[1], ['23 CB 26 01 00 20 48 08 20 C8 00 00 00 40 14 04 3C 01']); self.assertEqual(self.ac(), {'power': True, 'mode': 'heat', 'temp': 24, 'fan': 'auto'})
    def test_止まっているときの暑いは送らない(self):
        r, sent = self.press('hot'); self.assertEqual((r['ok'], r['sent'], sent), (True, 0, [])); self.assertIn('止まっている', r['message'])
        self.press('cold'); self.press('stop'); self.assertEqual((self.note('hot'), self.press('hot')[1], self.ac()['power']), ('停止中', [], False))
    def test_止めるはいつでも送りそのあとの寒いは25に戻る(self):
        self.press('cold'); self.press('cold')
        for _ in range(2): self.assertEqual(len(self.press('stop')[1]), 1); self.assertFalse(self.ac()['power'])
        self.assertEqual(self.note('cold'), '暖房 25℃')
    def test_下限で止まり送らない(self):
        self.press('cold')
        for _ in range(9): self.assertEqual(len(self.press('hot')[1]), 1)
        self.assertEqual((self.note('hot'), self.ac()['temp']), ('暖房 16℃（下限）', 16)); r, sent = self.press('hot'); self.assertEqual((sent, r['message']), ([], '16℃が下限なので、送っていません'))
    def test_風量と運転の種類は変えない(self):
        self.app.make_kaden().run('ac', ['冷房', '27', '風量', '静か']); self.remo.sent.clear(); self.press('hot'); self.assertEqual(self.ac(), {'power': True, 'mode': 'cool', 'temp': 26, 'fan': 'quiet'})
    def test_止めるは設定から外せる(self):
        p = self.t / 'app.json'; c = json.loads(p.read_text()); c['panels'][0]['buttons'].pop(); p.write_text(json.dumps(c)); self.assertEqual(len(self.app.view()['panels'][0]['buttons']), 2)
    def test_上限で止まる(self):
        for _ in range(9): self.press('cold')
        self.assertEqual((self.ac()['temp'], len(self.remo.sent), self.note('cold')), (31, 7, '暖房 31℃（上限）'))


class Summer(Base):
    month = 7
    def test_暑いは冷房27で起動しもう一度で1度下げる(self):
        self.assertEqual((self.note('hot'), self.note('cold')), ('冷房 27℃', '停止中')); self.press('hot'); self.press('hot')
        self.assertEqual(self.ac(), {'power': True, 'mode': 'cool', 'temp': 26, 'fan': 'auto'}); self.press('cold'); self.press('cold'); self.assertEqual((self.ac()['power'], self.ac()['temp']), (True, 28)); self.press('stop'); self.assertEqual(self.press('cold')[1], [])
    def test_季節の境目(self):
        got = []
        for m in range(1, 13): self.month = m; self.app.now = lambda: datetime(2027, m, 1); got.append(self.app.season()[0])
        self.assertEqual(''.join(got), 'wwwwssssssww')


class Tv(Base):
    def test_それぞれの番号と回数(self):
        for id, c, n in (('tv_on', 'C4 3B', 1), ('tv_off', 'C5 3A', 1), ('loud', '03 FC', 3), ('quiet', '02 FD', 3), ('ps5', 'CE 31', 1), ('switch', 'DA 25', 1), ('a8', 'E9 16', 1)):
            self.assertEqual(self.press(id)[1], [f'04 FB {c}'] * n, id)
    def test_途中の失敗で止まる(self):
        real = self.remo.send
        def send(s):
            if len(self.remo.sent) == 1: self.remo.fail = True
            return real(s)
        self.remo.send = send; r, _ = self.press('loud'); self.assertEqual((r['ok'], r['sent'], len(self.remo.sent)), (False, 1, 2)); self.assertIn('1 回は送れています', r['error']['message'])


class Examples(Base):
    def test_見本の設定がそのまま読める(self):
        for f in ('app.json', 'devices.json'): shutil.copy(FIX.parent.parent / 'examples' / f, self.t / f)
        self.assertEqual([len(p['buttons']) for p in self.app.view()['panels']], [3, 4, 3])


class Safety(Base):
    def test_同じ番号は2回送らない(self):
        a = self.app.press('ps5', 'a' * 32, 'HDMI1'); b = self.app.press('ps5', 'a' * 32, 'HDMI1'); self.assertEqual((len(self.remo.sent), a['ok'], b['duplicate']), (1, True, True))
    def test_失敗も同じ番号なら送り直さない(self):
        self.remo.fail = True
        for _ in range(2): self.assertFalse(self.app.press('ps5', 'a' * 32, 'HDMI1')['ok'])
        self.assertEqual(len(self.remo.sent), 1)
    def test_画面が古いと送らない(self):
        self.press('cold')
        with self.assertRaises(KadenError) as c: self.app.press('cold', 'b' * 32, '暖房 25℃')
        self.assertEqual((c.exception.code, len(self.remo.sent)), ('changed', 1))
    def test_同時に押すと順に送る(self):
        import time; now = []; most = []; real = self.remo.send
        def send(s): now.append(1); most.append(len(now)); time.sleep(0.03); now.pop(); return real(s)
        self.remo.send = send; out = []
        ts = [threading.Thread(target=lambda i=i, b=b, n=n: out.append(self.app.press(b, f'{i:032x}', n)['ok'])) for i, (b, n) in enumerate([('ps5', 'HDMI1'), ('loud', '音量 −3'), ('a8', 'HDMI3'), ('quiet', '音量 ＋3')])]
        [t.start() for t in ts]; [t.join() for t in ts]
        got = [ir.hexs(ir.decode(s)[0])[6:8] for s in self.remo.sent]
        self.assertEqual((out, max(most), len(got)), ([True] * 4, 1, 8))
        for c in ('02', '03'): i = got.index(c); self.assertEqual(got[i:i + 3], [c] * 3)
    def test_2人が同時に寒いを押しても1度だけ(self):
        self.press('cold'); out = []
        def go(i):
            try: out.append(self.app.press('cold', f'{i:032x}', '暖房 26℃')['ok'])
            except KadenError as e: out.append(e.code)
        ts = [threading.Thread(target=go, args=(i,)) for i in (91, 92)]; [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual((set(out), self.ac()['temp']), ({True, 'changed'}, 26))
    def test_待っても終わらなければ断る(self):
        self.app.wait = 0.1
        go, inside = threading.Event(), threading.Event(); real = self.remo.send
        self.remo.send = lambda s: (inside.set(), go.wait(5), real(s))[2]
        t = threading.Thread(target=self.app.press, args=('ps5', 'c' * 32, 'HDMI1')); t.start(); inside.wait(5)
        with self.assertRaises(KadenError) as c: self.app.press('a8', 'd' * 32, 'HDMI3')
        go.set(); t.join(); self.assertEqual((c.exception.code, len(self.remo.sent)), ('busy', 1))


class Http(Base):
    def setUp(self):
        super().setUp(); self.s = serve(self.app, ('127.0.0.1', 0)); self.s.RequestHandlerClass.log_message = lambda *a: None
        threading.Thread(target=self.s.serve_forever, daemon=True).start(); self.addCleanup(self.s.server_close); self.addCleanup(self.s.shutdown)
    def req(self, m, path, body=None, **h):
        c = http.client.HTTPConnection('127.0.0.1', self.s.server_port, timeout=5); head = {'Host': 'kaden.local', **{k.replace('_', '-'): v for k, v in h.items() if v is not None}}
        c.request(m, path, body, head); r = c.getresponse(); d = r.read(); c.close(); return r.status, d, r.headers
    GOOD = {'Origin': 'http://kaden.local', 'X_Kaden': '1', 'Content_Type': 'application/json'}
    def post(self, d=None, path='/api/press', **h): return self.req('POST', path, json.dumps(d or {'button': 'ps5', 'press': 'a' * 32, 'expect': 'HDMI1'}) if not isinstance(d, str) else d, **{**self.GOOD, **h})
    def test_正しい要求だけ送る(self):
        self.assertEqual(self.post()[0], 200); self.assertEqual(self.post()[0], 200); self.assertEqual(len(self.remo.sent), 1)
    def test_ほかのサイトや名前からは断る(self):
        for h in ({'Origin': 'http://evil.example'}, {'Origin': None}, {'Origin': 'null'}, {'X_Kaden': None}, {'Content_Type': 'text/plain'}, {'Host': 'evil.example', 'Origin': 'http://evil.example'}):
            self.assertEqual(self.post(**h)[0], 403, h)
        self.assertEqual(self.req('GET', '/', Host='evil.example')[0], 403); self.assertEqual(self.remo.sent, [])
    def test_家の外の住所からは断る(self):
        self.app.config['clients'] = ['192.0.2.0/24']; self.assertEqual((self.req('GET', '/')[0], self.post()[0], self.remo.sent), (403, 403, []))
    def test_家の人向けの言葉(self):
        self.remo.fail = True; m = json.loads(self.post()[1])['error']['message']; self.assertIn('もう一度押してください', m)
        self.assertNotIn('unverified', self.req('GET', '/api/state')[1].decode()); self.assertNotIn('未確認', self.req('GET', '/app.js')[1].decode())
    def test_ボタンの絵はみなある(self):
        html = self.req('GET', '/')[1].decode(); icons = {b['id']: b['icon'] for p in self.app.view()['panels'] for b in p['buttons'] if b['icon']}
        self.assertEqual(set(icons), {'tv_on', 'tv_off', 'loud', 'quiet', 'ps5', 'switch', 'a8'}); self.assertEqual(len(set(icons.values())), 7)
        for i in icons.values(): self.assertIn(f'id="i-{i}"', html)
    def test_登録したもの以外は断る(self):
        for d, s in (({'button': 'power', 'press': 'a' * 32, 'expect': ''}, 404), ({'button': 'ps5', 'press': 'x', 'expect': 'HDMI1'}, 400), ({'button': ['ps5'], 'press': 'a' * 32, 'expect': 'HDMI1'}, 400), ('[]', 400), ('{', 400), ('x' * 2000, 400)):
            self.assertEqual(self.post(d)[0], s, d)
        for p in ('/../devices.json', '/%2e%2e/README.md', '/api/run', '/app.json'): self.assertEqual(self.req('GET', p)[0], 404)
        self.assertEqual(self.remo.sent, [])
    def test_画面のファイル(self):
        for p in ('/', '/app.js', '/style.css', '/manifest.webmanifest', '/icon-180.png', '/icon-512.png', '/api/state'):
            s, b, h = self.req('GET', p); self.assertEqual((s, bool(b)), (200, True)); self.assertIn("default-src 'none'", h['Content-Security-Policy'])
