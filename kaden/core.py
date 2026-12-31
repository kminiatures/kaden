"""設定を読み、言葉を操作に直し、送る。画面への表示はしない（cli.py）。結果はそのまま JSON にできる dict"""
import fcntl
import json
import os
import re
import tempfile
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import ir, mitsubishi_ac
from .errors import KadenError
from .remo import Remo


def norm(s):
    # 「２４」→「24」。℃ は NFKC で °C になる
    return unicodedata.normalize('NFKC', s).strip().lower().replace('°c', '℃')


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.tmp-')
    with os.fdopen(fd, 'w') as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write('\n')
    os.replace(tmp, path)


class Kaden:
    def __init__(self, config_dir=None, state_dir=None, remo_factory=Remo):
        self.dir = Path(config_dir or os.environ.get('KADEN_CONFIG') or Path.home() / '.config/kaden')
        self.state_dir = Path(state_dir or os.environ.get('KADEN_STATE') or Path.home() / '.local/state/kaden')
        self.remo_factory = remo_factory
        self.config = self._read(self.dir / 'devices.json', None)
        if self.config is None:
            raise KadenError('no_config', f'設定がない: {self.dir / "devices.json"}')

    # ---- ファイル ----
    @staticmethod
    def _read(path, default):
        try:
            return json.loads(path.read_text())
        except FileNotFoundError:
            return default
        except ValueError as e:
            raise KadenError('bad_file', f'{path} が JSON として読めない: {e}') from None

    def _save_config(self):
        write_json(self.dir / 'devices.json', self.config)

    @contextmanager
    def _lock(self):
        """アプリと声が同時に呼んでも、1 つずつにする"""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with open(self.state_dir / 'lock', 'w') as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield

    def _state(self):
        return self._read(self.state_dir / 'state.json', {})

    # ---- 探す ----
    @staticmethod
    def _match(items, word, what, code):
        w = norm(word)
        for key, v in items.items():
            if w in {norm(x) for x in [key, v.get('label', key), *v.get('aliases', [])]}:
                return key, v
        names = '・'.join(v.get('label', k) for k, v in items.items())
        raise KadenError(code, f'{what}が見つからない: {word}（あるもの: {names or "なし"}）')

    def device(self, word):
        return self._match(self.config['devices'], word, '家電', 'no_device')

    def remo(self, key):
        r = self.config['remos'].get(key)
        if r is None:
            raise KadenError('no_remo', f'設定に Remo がない: {key}')
        return self.remo_factory(r['name'], self._state().get('remo_ip', {}).get(key) or r.get('ip'))

    # ---- 操作 ----
    def plan(self, device_word, words):
        """送る中身を決めるだけ（通信しない）"""
        key, dev = self.device(device_word)
        out = {'device': key, 'device_label': dev.get('label', key), 'remo': dev['remo']}
        words = [norm(w) for w in words]
        if dev['type'] == 'mitsubishi_ac':
            state = mitsubishi_ac.next_state(self._state().get('devices', {}).get(key), words)
            body = mitsubishi_ac.encode(state)
            sig = ir.mitsubishi(body)
            if ir.decode(sig) != [body, body] or mitsubishi_ac.read(body) != state:
                raise KadenError('bad_signal', '作った信号を読み戻すと合わない')
            unverified = [c for c in mitsubishi_ac.checks(state) if c not in dev.get('verified', [])]
            out |= {'action': 'off' if not state['power'] else state['mode'], 'label': mitsubishi_ac.label(state), 'state': state, 'unverified': unverified}
        elif dev['type'] == 'buttons':
            if not words:
                raise KadenError('no_action', '操作がない。「kaden list」で一覧が見られる')
            name, b = self._match(dev['buttons'], ''.join(words), f"{out['device_label']}の操作", 'no_action')
            sig = self._button_signal(b)
            out |= {'action': name, 'label': b.get('label', name), 'unverified': [] if b.get('verified') else [name]}
        else:
            raise KadenError('bad_config', f"知らない種類: {dev['type']}")
        out |= {'verified': not out['unverified'], 'bytes': [ir.hexs(f) for f in ir.decode(sig)]}
        return out, sig

    def _button_signal(self, b):
        if 'nec' in b:
            return ir.nec(int(b['nec']['address'], 16), int(b['nec']['command'], 16))
        sig = self._read(self.dir / 'signals' / b['signal'], None)
        if not sig or not sig.get('data'):
            raise KadenError('no_signal', f"信号のファイルがない: {b['signal']}")
        return {k: sig[k] for k in ('format', 'freq', 'data')}

    def run(self, device_word, words, dry_run=False):
        if dry_run:
            out, sig = self.plan(device_word, words)
            return {'ok': True, 'sent': False, 'dry_run': True, **out, 'signal': sig}
        with self._lock():
            out, sig = self.plan(device_word, words)
            remo = self.remo(out['remo'])
            status = remo.send(sig)
            at = datetime.now().astimezone().isoformat(timespec='seconds')
            st = self._state()
            st.setdefault('remo_ip', {})[out['remo']] = remo.ip
            if 'state' in out:
                st.setdefault('devices', {})[out['device']] = {**out['state'], 'sent_at': at}
            write_json(self.state_dir / 'state.json', st)
        return {'ok': True, 'sent': True, 'dry_run': False, **out, 'http_status': status, 'sent_at': at}

    def list(self):
        devs, last = [], self._state().get('devices', {})
        for key, d in self.config['devices'].items():
            if d['type'] == 'mitsubishi_ac':
                acts = [{'label': n, 'values': v, 'verified': (c in d.get('verified', [])) if c else ('fan' in d.get('verified', [])) if '風量' in n else None} for n, v, c in mitsubishi_ac.ACTIONS]
            else:
                acts = [{'name': k, 'label': b.get('label', k), 'aliases': b.get('aliases', []), 'verified': bool(b.get('verified'))} for k, b in d['buttons'].items()]
            devs.append({'name': key, 'label': d.get('label', key), 'aliases': d.get('aliases', []), 'remo': d['remo'], 'actions': acts, 'last': last.get(key)})
        return {'ok': True, 'devices': devs}

    def verify(self, device_word, words):
        """実機で動いたと人が確かめた操作に印を付ける"""
        key, d = self.device(device_word)
        if d['type'] == 'mitsubishi_ac':
            names = {**mitsubishi_ac.MODE_WORDS, **{w: 'off' for w in mitsubishi_ac.OFF}, **{w: 'fan' for w in mitsubishi_ac.FAN}}
            c = names.get(norm(''.join(words)))
            if not c:
                raise KadenError('no_action', '印を付けられるのは 暖房・冷房・除湿・停止・風量')
            d['verified'] = sorted({*d.get('verified', []), c})
        else:
            c, b = self._match(d['buttons'], ''.join(words), '操作', 'no_action')
            b['verified'] = True
        self._save_config()
        return {'ok': True, 'device': key, 'action': c, 'verified': True}

    # ---- 読み取って登録 ----
    def learn(self, device_word, button, aliases=(), new=False, remo=None, force=False, seconds=60, on_ready=None, sleep=time.sleep):
        """リモコンの信号を 1 つ待って登録する（Remo からは読むだけ）。前に受けたのと同じ信号は見分けられない"""
        try:
            key, dev = self.device(device_word)
        except KadenError:
            if not new:
                raise KadenError('no_device', f'家電がない: {device_word}（新しく足すなら --new を付ける）') from None
            key, dev = self._key(device_word), {'label': device_word, 'aliases': [], 'remo': remo or next(iter(self.config['remos'])), 'type': 'buttons', 'buttons': {}}
        if dev['type'] != 'buttons':
            raise KadenError('bad_action', f"{dev.get('label', key)}は信号を計算で作るので、登録はいらない")
        name = self._key(button)
        taken = {norm(x): k for k, b in dev['buttons'].items() for x in [k, b.get('label', k), *b.get('aliases', [])]}
        clash = {taken[norm(x)] for x in [button, name, *aliases] if norm(x) in taken}
        if clash:
            if not force:
                raise KadenError('exists', f'もうある名前: {"・".join(sorted(clash))}（置き換えるなら --force）')
            if len(clash) > 1:
                raise KadenError('exists', f'2 つ以上のボタンと重なる: {"・".join(sorted(clash))}')
            name = clash.pop()
        r = self.remo(remo or dev['remo'])
        before = r.latest()
        if on_ready:
            on_ready(r.name, seconds)
        sig, end = None, time.monotonic() + seconds
        while time.monotonic() < end:
            now = r.latest()
            if now and now != before:
                sig = now
                break
            sleep(0.7)
        if sig is None:
            raise KadenError('timeout', f'{seconds} 秒のあいだに新しい信号が来なかった（直前と同じボタンは見分けられない。別のボタンを一度押してからやり直す）')
        frames = ir.decode(sig)
        file = f'{key}-{name}.json'
        write_json(self.dir / 'signals' / file, sig)
        old = dev['buttons'].get(name, {})
        dev['buttons'][name] = {'label': old.get('label', button), 'aliases': sorted({*old.get('aliases', []), *aliases}), 'signal': file, 'verified': False}
        self.config['devices'][key] = dev
        self._save_config()
        return {'ok': True, 'device': key, 'action': name, 'file': str(self.dir / 'signals' / file), 'bytes': [ir.hexs(f) for f in frames], 'readable': bool(frames), 'verified': False}

    @staticmethod
    def _key(s):
        """ファイルの名前にも使うので、記号は _ にする"""
        k = re.sub(r'[^\w-]+', '_', norm(s)).strip('_')
        if not k:
            raise KadenError('bad_name', f'名前に使えない: {s}')
        return k
