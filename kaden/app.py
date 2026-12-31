"""
画面のボタン（~/.config/kaden/app.json）を、kaden の操作に直す。HTTP のことは知らない（web.py）。
ボタンの中身は 2 通り:
- words と repeat: その操作を repeat 回送る
- start（mode・temp）と again: 止まっていれば start で起動。もう同じ運転を送ってあれば、温度を again だけ変える
- step: 運転中なら、その運転のまま温度を step だけ変える。止まっていれば何も送らない
温度が上限・下限のときも送らない。winter・summer で季節ごとに分けられる
"""
import threading
import time
from collections import OrderedDict
from datetime import datetime

from . import mitsubishi_ac as ac
from .core import Kaden
from .errors import KadenError


# 家の人に見せる言葉。詳しい中身はサーバーの記録（kaden-app log）に残す
HOME = {
    'busy': 'ほかの操作を送っているところです。少し待って、もう一度押してください',
    'changed': '表示が新しくなりました。見てから、もう一度押してください',
    'no_button': '画面が古いようです。開き直してください',
    'remo_not_found': 'リモコンの機械（Nature Remo）が見つかりません。コンセントを確かめてください',
    'remo_unreachable': 'リモコンの機械（Nature Remo）から返事がありません。家電を見て、動いていなければもう一度押してください',
    'remo_error': 'リモコンの機械（Nature Remo）がうまく送れませんでした。少し待って、もう一度押してください',
}


def for_home(code):
    return HOME.get(code, '家電の画面の設定に問題があります。直せる人に知らせてください')


class App:
    def __init__(self, make_kaden=Kaden, now=datetime.now, sleep=time.sleep):
        self.make_kaden, self.now, self.sleep = make_kaden, now, sleep
        self.config = self._load(make_kaden())
        self.wait = 8  # 同時に押されたとき、前の人の分が終わるのを待つ秒数
        self._busy = threading.Lock()
        self._done = OrderedDict()  # 押したときの番号 → 結果。同じ番号がもう一度来ても送らない

    def _load(self, k):
        c = k._read(k.dir / 'app.json', None)
        if c is None:
            raise KadenError('no_config', f"設定がない: {k.dir / 'app.json'}")
        return c

    def season(self):
        return 'winter' if self.now().month in self.config['winter_months'] else 'summer'

    def _resolve(self, k, b):
        """ボタン → （家電、言葉、回数、何が送られるか、送らない訳）。通信しない"""
        spec = {**b, **b.get(self.season(), {})}
        repeat = spec.get('repeat', 1)
        if type(repeat) is not int or not 1 <= repeat <= 10:
            raise KadenError('bad_config', f"回数は 1〜10: {b['id']}")
        if 'start' in spec or 'step' in spec:
            last = k._state().get('devices', {}).get(b['device']) or {}
            on, fan = bool(last.get('power')), 'auto'
            if 'step' in spec:
                if not on:
                    return b['device'], [], 0, '停止中', 'エアコンは止まっているので、送っていません'
                mode, fan, change = last['mode'], last['fan'], spec['step']
            else:
                mode, temp, change = spec['start']['mode'], spec['start']['temp'], spec.get('again', 0)
                on = on and last['mode'] == mode
            if on:
                temp = min(ac.MAX, max(ac.MIN, last['temp'] + change))
                if change and temp == last['temp']:
                    end = '下限' if change < 0 else '上限'
                    return b['device'], [], 0, f'{ac.MODE_JA[mode]} {temp}℃（{end}）', f'{temp}℃が{end}なので、送っていません'
            words = [mode, str(temp), '風量', fan]
        else:
            words = spec['words']
        plan, _ = k.plan(b['device'], words)
        note = spec.get('note', plan['label'].replace(' 風量自動', ''))
        return b['device'], words, repeat, note, None

    def view(self):
        k = self.make_kaden()
        self.config = self._load(k)
        last, panels = k._state().get('devices', {}), []
        for p in self.config['panels']:
            buttons = []
            for b in p['buttons']:
                note = self._resolve(k, b)[3]
                buttons.append({'id': b['id'], 'label': b['label'], 'look': b.get('look', ''), 'icon': b.get('icon', ''), 'note': note})
            s = last.get(p['device'])
            panels.append({'label': p['label'], 'columns': p.get('columns', 2), 'buttons': buttons,
                           'last': {'label': ac.label(s).replace(' 風量自動', ''), 'at': s['sent_at']} if s else None})
        return {'ok': True, 'season': self.season(), 'panels': panels}

    def press(self, button_id, press_id, expect):
        """
        1 回押した分を送る。press_id は押すたびに画面が作る番号、expect は画面に出ていた「何が送られるか」。
        画面が古くて expect と違うときは、送らずに断る
        """
        if not self._busy.acquire(timeout=self.wait):
            raise KadenError('busy', 'ほかの操作を送っているところ')
        try:
            if press_id in self._done:
                return {**self._done[press_id], 'duplicate': True}
            k = self.make_kaden()
            self.config = self._load(k)
            b = next((b for p in self.config['panels'] for b in p['buttons'] if b['id'] == button_id), None)
            if b is None:
                raise KadenError('no_button', 'このボタンは登録されていない')
            device, words, repeat, note, skip = self._resolve(k, b)
            if note != expect:
                raise KadenError('changed', f'送る内容が「{note}」に変わっていたので、送っていない。もう一度押してください')
            if skip:
                print(f'{b["id"]} {note}: 送らない', flush=True)
                r = self._done[press_id] = {'ok': True, 'label': b['label'], 'note': note, 'sent': 0, 'message': skip}
                return r
            sent, r = 0, None
            try:
                for i in range(repeat):
                    if i:
                        self.sleep(self.config.get('repeat_gap_seconds', 0.3))
                    k.run(device, words)
                    sent += 1
                print(f'{b["id"]} {note}: {sent} 回受け付けた', flush=True)
                r = {'ok': True, 'label': b['label'], 'note': note, 'sent': sent}
            except KadenError as e:
                print(f'{b["id"]} {sent}/{repeat} 回で失敗: {e.code} {e.message}', flush=True)
                part = f'（{repeat} 回のうち {sent} 回は送れています）' if sent else ''
                r = {'ok': False, 'sent': sent, 'error': {'code': e.code, 'message': for_home(e.code) + part}}
            self._done[press_id] = r
            while len(self._done) > 200:
                self._done.popitem(last=False)
            return r
        finally:
            self._busy.release()
