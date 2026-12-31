"""
Nature Remo の Local API。名前（mDNS）で探し、だめなときだけ前のアドレスを使う。
前のアドレスは、別の機器に変わっているかもしれないので、MAC の終わり（名前の終わりの 6 桁）が同じときだけ使う。
"""
import json
import subprocess
import urllib.error
import urllib.request

from .errors import KadenError

HEADERS = {'X-Requested-With': 'local', 'Accept': 'application/json', 'Content-Type': 'application/json'}


def _mdns(name):
    try:
        r = subprocess.run(['avahi-resolve', '-4', '-n', f'{name}.local'], capture_output=True, text=True, timeout=4)
    except (OSError, subprocess.TimeoutExpired):
        return None
    parts = r.stdout.split()
    return parts[1] if r.returncode == 0 and len(parts) == 2 else None


def _mac(ip):
    with open('/proc/net/arp') as f:
        return next((x[3] for x in map(str.split, f) if x and x[0] == ip), '')


class Remo:
    def __init__(self, name, last_ip=None, port=80, mdns=_mdns, mac=_mac):
        self.name, self.last_ip, self.port, self._find, self._mac = name, last_ip, port, mdns, mac
        self.ip = None

    def address(self):
        if self.ip:
            return self.ip
        ip = self._find(self.name)
        if not ip and self.last_ip:
            try:
                self._request(self.last_ip, None)  # 近所の表（ARP）に載せるため、先に読む
            except KadenError:
                pass
            if self._mac(self.last_ip).replace(':', '').upper().endswith(self.name[-6:].upper()):
                ip = self.last_ip
        if not ip:
            raise KadenError('remo_not_found', f'{self.name} が見つからない（電源と、この PC と同じネットワークかを見る）')
        self.ip = ip
        return ip

    def _request(self, ip, body):
        req = urllib.request.Request(f'http://{ip}:{self.port}/messages', data=body, headers=HEADERS, method='GET' if body is None else 'POST')
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, b''
        except OSError as e:
            raise KadenError('remo_unreachable', f'{self.name}（{ip}）と通信できない: {e}') from None

    def latest(self):
        """最後に受けた信号。まだ受けていなければ None（読むだけ）"""
        status, body = self._request(self.address(), None)
        if status == 404 or not body:
            return None
        if status != 200:
            raise KadenError('remo_error', f'{self.name} が {status} を返した')
        return json.loads(body)

    def send(self, sig):
        """1 回だけ送る。届いたか分からないときも、やり直さない（音量や電源が 2 回動くのを防ぐ）"""
        status, _ = self._request(self.address(), json.dumps(sig, separators=(',', ':')).encode())
        if status != 200:
            raise KadenError('remo_error', f'{self.name} が {status} を返した（送り直していない）')
        return status
