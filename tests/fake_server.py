"""画面を見るための、にせのサーバー（家電には送らない）。python3 -m tests.fake_server ポート 月"""
import json, shutil, sys, tempfile, time
from datetime import datetime
from pathlib import Path
from kaden.app import App
from kaden.core import Kaden
from kaden.web import serve
from tests.test_kaden import FIX, FakeRemo

port, month = int(sys.argv[1]), int(sys.argv[2])
t = Path(tempfile.mkdtemp()); (t / 'signals').mkdir(); shutil.copy(FIX / 'tv-volume-up.json', t / 'signals/tv-volume_up.json')
shutil.copy(FIX / 'devices.json', t / 'devices.json')
(t / 'app.json').write_text(json.dumps({**json.loads((FIX / 'app.json').read_text()), 'clients': ['127.0.0.1/32'], 'hosts': [f'127.0.0.1:{port}']}))


class Slow(FakeRemo):
    def send(self, sig):
        time.sleep(0.4); self.fail = (t / 'fail').exists(); return super().send(sig)


remo = Slow()
print(t, flush=True)
serve(App(lambda: Kaden(t, t / 'state', lambda n, ip: remo), lambda: datetime.now().replace(month=month, day=15)), ('127.0.0.1', port)).serve_forever()
