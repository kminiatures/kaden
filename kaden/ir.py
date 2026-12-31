"""赤外線の信号（オン・オフの長さの列、us）と、バイト列の行き来。下位ビットが先"""


def _bits(data, mark, zero, one):
    out = []
    for byte in data:
        for k in range(8):
            out += [mark, one if byte >> k & 1 else zero]
    return out


def signal(data):
    """Remo の Local API に渡す形"""
    return {'format': 'us', 'freq': 38, 'data': data}


def nec(address: int, command: int):
    """NEC（LG のテレビなど）。番号と、その反転を送る"""
    body = [address, address ^ 0xFF, command, command ^ 0xFF]
    return signal([9000, 4500] + _bits(body, 560, 560, 1690) + [560])


def mitsubishi(body):
    """三菱エアコン（18 バイトを 2 回）。長さは IRremoteESP8266 の MITSUBISHI_AC"""
    one = [3400, 1750] + _bits(body, 450, 420, 1300) + [440]
    return signal(one + [15500] + one)


def decode(sig):
    """長い休みで分けたバイト列のリストにする。端数のビットがあるもの（途中で切れた信号）は入れない"""
    d, frames, i = sig['data'], [], 0
    while i + 1 < len(d):
        if d[i] < 2000:
            i += 1
            continue
        i += 2
        bits = []
        while i + 1 < len(d) and d[i] < 2000 and d[i + 1] < 2500:
            bits.append(int(d[i + 1] > 850))
            i += 2
        if bits and len(bits) % 8 == 0:
            frames.append(bytes(sum(b << k for k, b in enumerate(bits[n:n + 8])) for n in range(0, len(bits), 8)))
        i += 2  # 終わりの印と、その後ろの休み
    return frames


def hexs(b):
    return ' '.join(f'{x:02X}' for x in b)
