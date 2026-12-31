"""
三菱エアコン（リモコン WG151、MSZ-ZW565S）。毎回すべての設定を 18 バイトで送る。
並びは IRremoteESP8266 の Mitsubishi144Protocol。土台は、実機のリモコンから読んだ「暖房 24℃・風量自動」で、
風向きなどの分からないところはそのまま残す。
"""
from .errors import KadenError

BASE = bytes.fromhex('23CB26010020480820C80000004014043C01')
MIN, MAX = 16, 31
# 6 番のモードのビットと、8 番の下位 4 ビット（モードごとに決まった値）
MODES = {'heat': (0x08, 0x0), 'cool': (0x18, 0x6), 'dry': (0x10, 0x2)}
FANS = {'auto': 0, '1': 1, '2': 2, '3': 3, '4': 4, 'quiet': 5}

MODE_JA = {'heat': '暖房', 'cool': '冷房', 'dry': '除湿'}
FAN_JA = {'auto': '自動', 'quiet': '静か'}
MODE_WORDS = {'heat': 'heat', '暖房': 'heat', 'cool': 'cool', '冷房': 'cool', 'dry': 'dry', '除湿': 'dry', 'ドライ': 'dry'}
FAN_WORDS = {'auto': 'auto', '自動': 'auto', 'quiet': 'quiet', '静か': 'quiet', 'しずか': 'quiet', '1': '1', '2': '2', '3': '3', '4': '4'}
OFF = {'off', 'stop', '停止', '止める', '消す', '切'}
ON = {'on', '運転', 'つける', '入'}
TEMP = {'temp', '温度'}
FAN = {'fan', '風量'}
UP = {'up', '上げる', '上げて', '+1'}
DOWN = {'down', '下げる', '下げて', '-1'}
JOINED = {'温度上げる': ['温度', '上げる'], '温度下げる': ['温度', '下げる'], 'temp_up': ['temp', 'up'], 'temp_down': ['temp', 'down']}

ACTIONS = [
    ('暖房 / heat', '16〜31（省くと前の温度）', 'heat'), ('冷房 / cool', '16〜31（省くと前の温度）', 'cool'),
    ('除湿 / dry', '16〜31（省くと前の温度）', 'dry'), ('温度 / temp', '16〜31、上げる/up、下げる/down', None),
    ('風量 / fan', '自動/auto、静か/quiet、1〜4', None), ('運転 / on', '前の設定でつける', None), ('停止 / off', '', 'off'),
]


def temperature(word):
    try:
        t = int(word.removesuffix('℃').removesuffix('°C').removesuffix('度'))
    except ValueError:
        raise KadenError('bad_value', f'温度が読めない: {word}（{MIN}〜{MAX} の整数）') from None
    if not MIN <= t <= MAX:
        raise KadenError('out_of_range', f'温度は {MIN}〜{MAX}℃: {t}')
    return t


def next_state(prev, words):
    """前に送った設定と言葉から、次の設定（power・mode・temp・fan）を決める。前の設定がいるのに、なければエラー"""
    s = dict(prev or {})
    words = [w for x in words for w in JOINED.get(x, [x])]
    if not words:
        raise KadenError('no_action', '操作がない（例: 暖房 24、温度 上げる、停止）')
    had_power = bool(s.get('power'))
    i, turned = 0, None

    def take(what):
        nonlocal i
        if i >= len(words):
            raise KadenError('no_value', f'{what}の値がない')
        i += 1
        return words[i - 1]

    def number(w):
        return w[:1].isdigit() or w[:1] == '-' and w[1:2].isdigit()

    while i < len(words):
        w = take('操作')
        if w in MODE_WORDS:
            s['mode'], turned = MODE_WORDS[w], True
            if i < len(words) and number(words[i]):
                s['temp'] = temperature(take('温度'))
        elif w in OFF:
            if len(words) > 1:
                raise KadenError('bad_action', '停止は、ほかの操作と一緒に使えない')
            turned = False
        elif w in ON:
            turned = True
        elif w in TEMP:
            v = take('温度')
            if v in UP or v in DOWN:
                if 'temp' not in s:
                    raise KadenError('no_state', '前に送った温度が分からない。「暖房 24」のように数字で指定する')
                s['temp'] = temperature(str(s['temp'] + (1 if v in UP else -1)))
            else:
                s['temp'] = temperature(v)
        elif w in FAN:
            v = take('風量')
            if v not in FAN_WORDS:
                raise KadenError('bad_value', f'風量は 自動・静か・1〜4: {v}')
            s['fan'] = FAN_WORDS[v]
        else:
            raise KadenError('bad_action', f'エアコンにない操作: {w}')
    if turned is None and not had_power:
        raise KadenError('no_state', '運転中かどうかが分からない（最後に送ったのが停止か、まだ送っていない）。「暖房 24」のように運転の種類から指定する')
    if turned is not None:
        s['power'] = turned
    if turned is False:
        # 前の設定がなくても止められるように、土台の値で埋める
        s = {'mode': 'heat', 'temp': 24, 'fan': 'auto', **s}
    s.setdefault('fan', 'auto')
    for k, name in (('mode', '運転の種類'), ('temp', '温度')):
        if k not in s:
            raise KadenError('no_state', f'前に送った{name}が分からない。「暖房 24」のように両方を指定する')
    return {k: s[k] for k in ('power', 'mode', 'temp', 'fan')}


def encode(s):
    if type(s['temp']) is not int or not MIN <= s['temp'] <= MAX:
        raise KadenError('out_of_range', f"温度は {MIN}〜{MAX}℃: {s['temp']}")
    b = bytearray(BASE)
    mode, low = MODES[s['mode']]
    b[5] = b[5] & ~0x20 | (0x20 if s['power'] else 0)
    b[6] = b[6] & ~0x38 | mode
    b[7] = b[7] & ~0x1F | (s['temp'] - MIN)
    b[8] = b[8] & 0xF0 | low
    fan = FANS[s['fan']]
    b[9] = b[9] & ~0x87 | fan | (0x80 if fan == 0 else 0)
    b[17] = sum(b[:17]) & 0xFF
    return bytes(b)


def read(b):
    """18 バイトから設定を読む（確かめ用）。形か検算が合わなければエラー"""
    if len(b) != 18 or b[:5] != BASE[:5] or sum(b[:17]) & 0xFF != b[17]:
        raise KadenError('bad_signal', '三菱エアコンの信号の形ではない')
    modes = {v[0]: k for k, v in MODES.items()}
    fans = {v: k for k, v in FANS.items()}
    return {'power': bool(b[5] & 0x20), 'mode': modes.get(b[6] & 0x38), 'temp': (b[7] & 0x0F) + MIN, 'fan': fans.get(b[9] & 7)}


def label(s):
    if not s['power']:
        return '停止'
    return f"{MODE_JA[s['mode']]} {s['temp']}℃ 風量{FAN_JA.get(s['fan'], s['fan'])}"


def checks(s):
    """この送信に含まれる、実機での確認が要るもの。設定ファイルの verified と比べる"""
    if not s['power']:
        return ['off']
    return [s['mode']] + ([] if s['fan'] == 'auto' else ['fan'])
