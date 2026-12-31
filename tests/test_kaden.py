"""実機の Remo には一切つながらない（にせの Remo を渡す）。python3 -m unittest"""
import io, json, shutil, sys, tempfile, threading, unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from kaden import cli, ir, mitsubishi_ac as ac
from kaden.core import Kaden
from kaden.errors import KadenError
from kaden.remo import Remo

FIX = Path(__file__).parent / 'fixtures'
fix = lambda n: json.loads((FIX / n).read_text())
HEAT = {'power': True, 'mode': 'heat', 'temp': 24, 'fan': 'auto'}
CONFIG = {'remos': {'r': {'name': 'Remo-ABCDEF', 'ip': '192.0.2.1'}}, 'devices': {
    'aircon': {'label': 'エアコン', 'aliases': ['ac'], 'remo': 'r', 'type': 'mitsubishi_ac', 'verified': ['heat']},
    'tv': {'label': 'テレビ', 'remo': 'r', 'type': 'buttons', 'buttons': {
        'volume_up': {'label': '音量上げる', 'signal': 'up.json', 'verified': True},
        'mute': {'label': '消音', 'nec': {'address': '04', 'command': '09'}, 'verified': False}}}}}


class FakeRemo:
    def __init__(self, name='Remo-ABCDEF', ip=None):
        self.name, self.ip, self.sent, self.queue, self.fail = name, '192.0.2.1', [], [], False

    def latest(self):
        return self.queue.pop(0) if len(self.queue) > 1 else (self.queue[0] if self.queue else None)

    def send(self, sig):
        self.sent.append(sig)
        if self.fail:
            raise KadenError('remo_error', 'x')
        return 200


class Base(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.t)
        (self.t / 'signals').mkdir(); shutil.copy(FIX / 'tv-volume-up.json', self.t / 'signals/up.json')
        (self.t / 'devices.json').write_text(json.dumps(CONFIG))
        self.remo = FakeRemo()
        self.k = Kaden(self.t, self.t / 'state', lambda n, ip: self.remo)

    def err(self, code, *a, **kw):
        with self.assertRaises(KadenError) as c:
            self.k.run(*a, **kw)
        self.assertEqual(c.exception.code, code)
        self.assertEqual(self.remo.sent, [])


class Signals(unittest.TestCase):
    def test_暖房24は読み取った信号と同じ18バイト(self):
        self.assertEqual(ir.decode(fix('aircon-heat-24.json'))[-1], ac.encode(HEAT))

    def test_暖房25は実機に送った信号と全部同じ(self):
        self.assertEqual(ir.mitsubishi(ac.encode({**HEAT, 'temp': 25})), fix('aircon-heat-25-sent.json'))

    def test_音量上げるはNECで作っても同じ中身(self):
        self.assertEqual(ir.decode(fix('tv-volume-up.json'))[0], ir.decode(ir.nec(4, 2))[0])

    def test_全部の組み合わせを読み戻せる(self):
        for p in (True, False):
            for m in ac.MODES:
                for t in range(16, 32):
                    for f in ac.FANS:
                        s = {'power': p, 'mode': m, 'temp': t, 'fan': f}; b = ac.encode(s)
                        self.assertEqual(ac.read(b), s)
                        self.assertEqual(ir.decode(ir.mitsubishi(b)), [b, b])

    def test_モードごとの決まった値と停止(self):
        self.assertEqual((ac.encode({**HEAT, 'mode': 'cool'})[6:9:2], ac.encode({**HEAT, 'mode': 'dry'})[6:9:2]), (b'\x58\x26', b'\x50\x22'))
        off = ac.encode({**HEAT, 'power': False}); self.assertEqual((off[5], off[6:17]), (0, ac.BASE[6:17]))

    def test_途中で切れた信号は中身なし(self):
        s = fix('aircon-heat-25-sent.json'); self.assertEqual(ir.decode({**s, 'data': s['data'][:100]}), [])


class Operations(Base):
    def test_日本語と英語と全角(self):
        for d, w in (('エアコン', ['暖房', '24']), ('ac', ['heat', '24']), ('AC', ['暖房', '２４℃']), ('エアコン', ['暖房', '24度'])):
            self.assertEqual(self.k.plan(d, w)[0]['state'], HEAT)

    def test_dry_runは送らず覚えもしない(self):
        r = self.k.run('エアコン', ['暖房', '24'], dry_run=True)
        self.assertEqual((r['sent'], self.remo.sent), (False, [])); self.assertFalse((self.t / 'state/state.json').exists())

    def test_温度だけ変える(self):
        self.err('no_state', 'ac', ['温度', '上げる']); self.err('no_state', 'ac', ['温度', '22'])
        self.k.run('ac', ['heat', '24', 'fan', '3'])
        self.assertEqual(self.k.run('ac', ['温度上げる'])['state'], {**HEAT, 'temp': 25, 'fan': '3'})
        self.assertEqual(self.k.run('ac', ['temp', '22'])['state']['temp'], 22)

    def test_停止のあと温度だけでは動かさない(self):
        self.k.run('ac', ['heat', '24']); self.k.run('ac', ['停止']); n = len(self.remo.sent)
        with self.assertRaises(KadenError): self.k.run('ac', ['温度', '上げる'])
        self.assertEqual(len(self.remo.sent), n); self.assertEqual(self.k.run('ac', ['on'])['state'], HEAT)

    def test_前の設定がなくても停止できる(self):
        self.assertFalse(self.k.run('ac', ['off'])['state']['power'])

    def test_範囲の外と間違いは送らない(self):
        for w in (['暖房', '15'], ['暖房', '32'], ['暖房', '-5'], ['温度', '24.5']): self.err('out_of_range' if '.' not in w[1] else 'bad_value', 'ac', w)
        self.err('bad_value', 'ac', ['heat', '24', '風量', '9']); self.err('bad_action', 'ac', ['停止', '暖房']); self.err('bad_action', 'ac', ['おどる'])
        self.err('no_device', '冷蔵庫', ['on']); self.err('no_action', 'テレビ', ['おどる']); self.err('no_action', 'ac', [])
        self.k.run('ac', ['heat', '31'])
        with self.assertRaises(KadenError): self.k.run('ac', ['温度', '上げる'])
        self.assertEqual(len(self.remo.sent), 1)

    def test_保存した信号はそのまま送る(self):
        r = self.k.run('テレビ', ['音量', '上げる']); self.assertEqual(self.remo.sent, [fix('tv-volume-up.json')]); self.assertTrue(r['verified'])

    def test_失敗したら1回で止まり設定を覚えない(self):
        self.remo.fail = True
        with self.assertRaises(KadenError): self.k.run('ac', ['heat', '24'])
        self.assertEqual(len(self.remo.sent), 1); self.assertFalse((self.t / 'state/state.json').exists())

    def test_未確認の印(self):
        self.assertEqual([self.k.plan(d, w)[0]['unverified'] for d, w in (('ac', ['heat', '20']), ('ac', ['heat', '20', 'fan', '1']), ('ac', ['off']), ('tv', ['mute']))], [[], ['fan'], ['off'], ['mute']])
        self.k.verify('tv', ['消音']); self.k.verify('ac', ['停止'])
        k = Kaden(self.t, self.t / 'state'); self.assertTrue(k.plan('tv', ['mute'])[0]['verified'] and k.plan('ac', ['off'])[0]['verified'])


class Learn(Base):
    def go(self, *a, **kw): return self.k.learn(*a, sleep=lambda s: None, **kw)

    def test_新しい信号だけを登録して送れる(self):
        old, new = ir.nec(1, 1), ir.nec(4, 0x39); self.remo.queue = [old, old, old, new]
        r = self.go('テレビ', '字幕', aliases=['cc']); self.assertEqual((r['bytes'], r['verified']), (['04 FB 39 C6'], False))
        Kaden(self.t, self.t / 'state', lambda n, ip: self.remo).run('tv', ['cc']); self.assertEqual(self.remo.sent, [new])

    def test_時間切れ重複知らない家電は変えない(self):
        before = (self.t / 'devices.json').read_text(); self.remo.queue = [ir.nec(1, 1)]
        for code, a, kw in (('timeout', ('テレビ', '字幕'), {'seconds': 0}), ('exists', ('テレビ', '消音'), {}), ('no_device', ('照明', '全灯'), {}), ('bad_action', ('ac', 'x'), {})):
            with self.assertRaises(KadenError) as c: self.go(*a, **kw)
            self.assertEqual(c.exception.code, code)
        self.assertEqual(before, (self.t / 'devices.json').read_text())

    def test_家電を足す・置き換える(self):
        self.remo.queue = [None, ir.nec(1, 1)]; self.go('照明', '全灯', new=True); self.assertEqual(self.k.plan('照明', ['全灯'])[0]['bytes'], ['01 FE 01 FE'])
        self.remo.queue = [None, ir.nec(4, 9)]; self.assertEqual(self.go('テレビ', '消音', force=True)['action'], 'mute')

    def test_名前で外のファイルに書かない(self):
        self.remo.queue = [None, ir.nec(1, 1)]; f = Path(self.go('テレビ', '../../x')['file']).resolve(); self.assertEqual(f.parent, (self.t / 'signals').resolve())


class Http(unittest.TestCase):
    """このテストの中で立てたサーバー（127.0.0.1）だけに送る"""
    def setUp(self):
        t = self; self.seen = []; self.code = 200
        class H(BaseHTTPRequestHandler):
            def do_GET(s): t.seen.append(('GET', s.headers['X-Requested-With'], s.headers['Expect'])); s.send_response(404); s.send_header('Content-Length', '0'); s.end_headers()
            def do_POST(s): t.seen.append(('POST', s.headers['X-Requested-With'], json.loads(s.rfile.read(int(s.headers['Content-Length']))))); s.send_response(t.code); s.send_header('Content-Length', '2'); s.end_headers(); s.wfile.write(b'{}')
            def log_message(s, *a): pass
        self.srv = HTTPServer(('127.0.0.1', 0), H); threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close); self.addCleanup(self.srv.shutdown); self.port = self.srv.server_port

    def remo(self, found='127.0.0.1', last=None, mac=''): return Remo('Remo-ABCDEF', last, self.port, lambda n: found, lambda ip: mac)

    def test_読むと送る(self):
        r = self.remo(); self.assertIsNone(r.latest()); sig = ir.nec(4, 2); self.assertEqual(r.send(sig), 200)
        self.assertEqual(self.seen, [('GET', 'local', None), ('POST', 'local', sig)])

    def test_エラーでも送り直さない(self):
        self.code = 500
        with self.assertRaises(KadenError): self.remo().send(ir.nec(4, 2))
        self.assertEqual(len(self.seen), 1)

    def test_前のアドレスはMACが合うときだけ(self):
        self.assertEqual(self.remo(None, '127.0.0.1', '00:11:22:ab:cd:ef').address(), '127.0.0.1')
        with self.assertRaises(KadenError): self.remo(None, '127.0.0.1', '00:11:22:33:44:55').send(ir.nec(4, 2))
        self.assertNotIn('POST', [x[0] for x in self.seen])


class Cli(Base):
    def out(self, *argv):
        o, e = io.StringIO(), io.StringIO()
        with redirect_stdout(o), redirect_stderr(e): c = cli.main(list(argv), self.k)
        return c, o.getvalue(), e.getvalue()

    def test_JSON(self):
        c, o, _ = self.out('エアコン', '暖房', '24', '--dry-run', '--json'); r = json.loads(o)
        self.assertEqual((c, r['ok'], r['sent'], r['bytes'][0]), (0, True, False, ir.hexs(ac.BASE)))
        c, o, _ = self.out('--json', 'ac', 'heat', '99'); self.assertEqual((c, json.loads(o)['error']['code']), (2, 'out_of_range'))

    def test_文字と一覧(self):
        self.assertIn('未確認', self.out('テレビ', '消音', '--dry-run')[1]); self.assertIn('音量上げる', self.out('一覧')[1])
        c, o, e = self.out('ac', 'heat', '99'); self.assertEqual((c, o), (2, '')); self.assertIn('16〜31', e)
        self.assertEqual(self.remo.sent, [])


if __name__ == '__main__':
    unittest.main()
