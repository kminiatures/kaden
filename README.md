# kaden — 家族で使う、家の中だけの家電リモコン

Nature Remo の Local API で、エアコンとテレビを操作します。ボタンは「暑い」「寒い」「うるさい」「聞こえない」。スマホのブラウザで開く画面と、コマンドがあります。

<img src="docs/screen.png" width="300" alt="エアコンとテレビのボタンが並ぶ画面">

- Python の標準ライブラリと、素の HTML / CSS / JavaScript だけ。追加のインストールもビルドもいらない
- Nature のクラウドを通らず、トークンもいらない
- 「寒い」は、止まっていれば暖房 25℃ で起動し、運転中なら 1℃ 上げる。「暑い」は 1℃ 下げる（夏は逆に、「暑い」で冷房 27℃）

> **家の中だけで使ってください。** ログインも暗号化もありません。同じネットワークの人は誰でも操作できます。インターネットに公開したり、ルーターでポートを開けたりしないでください。

## 対応と、確かめたこと

| 家電 | 実機で確かめた | まだ確かめていない |
|---|---|---|
| 三菱エアコン MSZ-ZW565S（リモコン WG151） | 暖房、停止 | 冷房、除湿、風量 |
| LG のテレビ | 電源（入・切の切り替え）、音量を上げる | 電源入・電源切、音量を下げる、HDMI の切り替えなど |

ほかの三菱エアコンで動くかは分かりません。ほかの家電は `kaden learn` で、リモコンの信号を読み取って登録できます（エアコンは不可）。

## はじめかた

必要なもの: Linux、Python 3.11 以上（確かめたのは 3.14）、同じネットワークの Nature Remo、`avahi-resolve`（avahi-utils など）。

家電がなくても、画面だけ試せます。信号は送りません（最後の数は月）。

```
python3 -m tests.fake_server 8797 12     # http://127.0.0.1:8797/
```

本物につなぐとき:

```
mkdir -p ~/.config/kaden
cp examples/devices.json examples/app.json ~/.config/kaden/
ln -s "$PWD/bin-kaden" ~/.local/bin/kaden
```

1. `~/.config/kaden/devices.json` の Remo の `name` と `ip` を自分のものに直す。名前は `avahi-browse -rt _remo._tcp` で見られる
2. `kaden エアコン 暖房 24 --dry-run` で中身を見てから、`--dry-run` を外して送る
3. `~/.config/kaden/app.json` の `listen`（この PC の住所）、`hosts`（ブラウザで開く名前）、`clients`（使ってよいネットワーク）を直す
4. `python3 -m kaden.web` で起動し、`http://この PC の住所:8753/` を開く。ファイアウォールがあれば、家のネットワークからの 8753 番を許可する

## コマンド

```
kaden エアコン 暖房 24        kaden ac heat 24
kaden エアコン 温度 上げる    kaden ac temp up
kaden エアコン 停止           kaden ac off
kaden テレビ 音量上げる       kaden tv volume_up
kaden list                    家電と操作の一覧（確認済み・未確認）
kaden learn テレビ 字幕       ボタンを読み取って登録（新しい家電は --new）
kaden verify テレビ 音量下げる  実機で動いた操作に印を付ける
```

`--dry-run` は送らずに中身だけ、`--json` は結果を JSON で出す。失敗したときの終了コードは 2。

## 知っておくこと
- エアコンは毎回すべての設定を送る。「温度だけ」は、**kaden で最後に送った設定**を元にする。付属のリモコンや Remo のアプリで変えた分は分からない。そのあとは `暖房 24` のように両方を指定する
- 停止のあとは、温度だけの指定は送らない（`暖房 24` か `運転`）
- Remo が受け付けたことまでは分かる。家電が動いたかは分からない。送り直しは自動ではしない
- `learn` は Remo が最後に受けた信号を見る。直前と同じボタンは見分けられないので、別のボタンを一度押してから
- 風向きなどは、読み取ったときの値のまま（`kaden/mitsubishi_ac.py` の `BASE`）

## 画面のボタンを変える
- ボタンは `~/.config/kaden/app.json`。画面を開き直すと反映。`listen` と `port` は起動し直してから
  - `winter_months` 季節の月 / `start` 起動の温度 / `again` もう一度押したときの変化 / `step` 運転中だけの温度の変化 / `repeat` 送る回数
- 「エアコンを止める」がいらなければ、`id` が `stop` の行を消す
- ボタンの絵は `web/index.html` の `<symbol id="i-名前">`。`app.json` の `icon` に名前を書く
- 家の人向けの言葉は `kaden/app.py` の `HOME`

## 自動で起動する・`kaden.local` で開く
`examples/kaden-app.service`（画面）と `examples/kaden-name.service`（名前。`avahi-publish` を使う）の場所と住所を直し、`~/.config/systemd/user/` に置く。

```
systemctl --user daemon-reload
systemctl --user enable --now kaden-app kaden-name
loginctl enable-linger      # ログイン前から動かすとき
```

`http://kaden.local:8753/` で開ける。`bin-kaden-app start|stop|restart|status|log` でまとめて操作できる。番号なしの `http://kaden.local/` にするなら、nginx などを前に置いて `Host` をそのまま渡し、`hosts` に `kaden.local` を足す。そのとき `clients` はプロキシの住所になるので、家の外を断る設定はプロキシの側に書く。

## しくみ
- `kaden/app.py` がボタンを操作に直し、`kaden/web.py` が HTTP、`kaden/core.py` の `Kaden` が中心。`Kaden().run('エアコン', ['暖房', '24'])` は、表示をせずに dict を返す
- 1 回押すごとに番号を付け、同じ番号は 2 回送らない。画面に出ていた内容と送る内容が違うときは、送らずに断る
- 何台で同時に押しても 1 つずつ順に送る。ほかのスマホで押した結果は 3 秒ほどで出る
- 接続元・Host・Origin・`X-Kaden` を確かめ、登録したボタンだけ受ける
- 設定は `~/.config/kaden/`、最後に送った設定は `~/.local/state/kaden/state.json`

## テスト
`python3 -m unittest tests.test_kaden tests.test_app`（実機にはつながない）

## 参考にしたもの
- 三菱エアコンの信号の並びと長さ: [IRremoteESP8266](https://github.com/crankyoldgit/IRremoteESP8266)（コードは使っていない）と、実機のリモコンから読んだ信号
- LG のテレビの番号: [Flipper-IRDB](https://github.com/Lucaslhm/Flipper-IRDB)（CC0）など

Nature Remo、三菱電機、LG などの各社とは関係のない、個人の作品です。

## ライセンス
[MIT](LICENSE)
