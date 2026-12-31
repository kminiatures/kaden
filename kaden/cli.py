"""コマンドの入り口。中身は core.Kaden"""
import argparse
import json
import sys

from .core import Kaden
from .errors import KadenError

HELP = """家電を Nature Remo から操作する

  kaden エアコン 暖房 24        kaden ac heat 24
  kaden エアコン 温度 上げる    kaden ac temp up
  kaden エアコン 停止           kaden ac off
  kaden テレビ 音量上げる       kaden tv volume_up

  kaden list                          家電と操作の一覧
  kaden learn テレビ 字幕             リモコンのボタンを読み取って登録（新しい家電は --new）
  kaden verify テレビ 音量下げる      実機で動いた操作に「確認済み」の印を付ける

  --dry-run  送らずに中身だけを見る      --json  結果を JSON で出す

エアコンは毎回すべての設定を送る。「温度だけ」は、このコマンドで最後に送った設定を元にする。
リモコンで変えた分は分からないので、そのあとは「暖房 24」のように運転と温度の両方を指定する。"""
SUB = {'list': 'list', '一覧': 'list', 'learn': 'learn', '登録': 'learn', 'verify': 'verify', '確認済み': 'verify'}


def parse(argv):
    p = argparse.ArgumentParser(prog='kaden', description=HELP, formatter_class=argparse.RawDescriptionHelpFormatter, usage=argparse.SUPPRESS)
    p.add_argument('--json', action='store_true', help=argparse.SUPPRESS)
    cmd = next((SUB[a] for a in argv if not a.startswith('-')), None) if next((a for a in argv if not a.startswith('-')), None) in SUB else 'run'
    if cmd != 'run':
        argv = argv.copy()
        argv.remove(next(a for a in argv if not a.startswith('-')))
    if cmd == 'learn':
        p.add_argument('device'); p.add_argument('button')
        p.add_argument('--alias', action='append', default=[]); p.add_argument('--new', action='store_true')
        p.add_argument('--remo'); p.add_argument('--force', action='store_true'); p.add_argument('--seconds', type=int, default=60)
    elif cmd != 'list':
        p.add_argument('device', nargs='?'); p.add_argument('words', nargs='*')
        if cmd == 'run':
            p.add_argument('--dry-run', action='store_true', help=argparse.SUPPRESS)
    a = p.parse_intermixed_args(argv)
    if cmd != 'list' and not a.device:
        p.print_help()
        raise SystemExit(0)
    return cmd, a


def text(cmd, r):
    if cmd == 'list':
        lines = []
        for d in r['devices']:
            lines.append(f"{d['label']}（{' / '.join([d['name'], *d['aliases']])}）  Remo: {d['remo']}" + (f"  最後に送った設定: {d['last']}" if d['last'] else ''))
            for a in d['actions']:
                mark = {True: '確認済み', False: '未確認  ', None: '        '}[a['verified']]
                lines.append(f"  {mark}  {a['label']}  {a.get('values') or a.get('name', '')}".rstrip())
        return '\n'.join(lines)
    if cmd == 'verify':
        return f"確認済みにした: {r['device']} {r['action']}"
    if cmd == 'learn':
        return f"登録した: {r['device']} {r['action']}\n  {r['file']}\n  中身: {' | '.join(r['bytes']) or '形式は分からない（そのまま送る分には使える。途中で切れた信号かもしれない）'}"
    head = '送っていない（--dry-run）' if r['dry_run'] else f"送った（Remo が受け付けた: {r['http_status']}）"
    return f"{head}: {r['device_label']} {r['label']}" + ('' if r['verified'] else f"  ※実機では未確認: {', '.join(r['unverified'])}") + (''.join(f'\n  {b}' for b in dict.fromkeys(r['bytes'])) if r['dry_run'] else '')


def main(argv=None, kaden=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd, a = parse(argv)
    try:
        k = kaden or Kaden()
        if cmd == 'list':
            r = k.list()
        elif cmd == 'verify':
            r = k.verify(a.device, a.words)
        elif cmd == 'learn':
            r = k.learn(a.device, a.button, a.alias, a.new, a.remo, a.force, a.seconds, on_ready=lambda n, s: print(f'{n} に向けて、ボタンを 1 回押してください（{s} 秒待ちます）', file=sys.stderr, flush=True))
        else:
            r = k.run(a.device, a.words, a.dry_run)
    except KadenError as e:
        print(json.dumps({'ok': False, 'error': {'code': e.code, 'message': e.message}}, ensure_ascii=False) if a.json else f'エラー: {e.message}', file=sys.stdout if a.json else sys.stderr)
        return 2
    print(json.dumps(r, ensure_ascii=False) if a.json else text(cmd, r))
    return 0
