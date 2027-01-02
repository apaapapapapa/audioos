# CPU キャッシュの利用と D-100 の音質を検証する

**問い**　同じ PCM をアルバム RAM から出すとき、CPU が必要なデータを早く参照できるようにすると、D-100 の出力や聴こえ方は変わるか。現時点で音質への効果は未検証。

[開発優先度 P1](playback-plan.md)の[自動計測とプリフェッチ試作](p1-measurements.md)を追加した。**キャッシュの挙動、再生性能、アナログ出力、聴き分け、好み**をそれぞれ判定する。試聴者に方式名、負荷、測定結果を伝えるのは回答を確定した後にする。

## 何を変えるか

[現行の先読み](../host-os/runtime/src/playback/memory.rs)は曲 ID ごとに PCM をプロセスの RAM に保持する。[再生スレッド](../host-os/runtime/src/playback.rs)はその一部を順に取り出して出力に渡す。OS のファイルキャッシュ、アプリが保持する PCM、CPU の L1 データキャッシュ・L2・最終レベルキャッシュ（LLC、機種によっては L3）を区別する。ファイル読取 0 回や [`mlock` によるページ固定](https://man7.org/linux/man-pages/man2/mlock.2.html)は、CPU キャッシュへの常駐を意味しない。

[出力ブロック](../audio-output/src/lib.rs)は 1 回最大 8,192 フレーム。常用形式では約 20 ms 分で、44.1 kHz／16 bit ステレオは 3,528 バイト、192 kHz／24 bit の 3 バイト詰めは 23,040 バイト。1 月 2 日のアルバム全体は 251,568,000 バイトだった。ブロックが小さくても、曲を順に一度だけ読む場合は同じ PCM を再利用する機会が少ない。追加の先読みが命令数やメモリ転送を増やす可能性も測る。

## 1. 試験機とカウンターを確認する

試験機で以下を実行する。モデル、カーネル、`perf` の版、対象コア、SMT、キャッシュ容量と共有 CPU、電源・周波数設定を記録する。初回は CPU 固定なし。別の CPU やコア配置の結果は別の組にする。

```bash
uname -r
lscpu
lscpu --caches
grep -H . /sys/devices/system/cpu/cpu[0-9]*/cache/index*/{level,type,size,coherency_line_size,shared_cpu_list}
perf version
perf list
```

[Linux のキャッシュ情報](https://www.kernel.org/doc/Documentation/ABI/testing/sysfs-devices-system-cpu)から、対象コアが使える LLC 1 個の容量と共有範囲を読む。同じ LLC を共有する CPU の容量を合算しない。PMU（ハードウェア性能カウンター）へのアクセスが制限されている場合やイベント非対応時は未測定とし、0 件に置き換えない。

## 2. 現行 Host で再利用間隔を変える

同じ長さの 2 つの音源を交互に流し、同じ PCM が格納されたメモリ領域を再び読むまでの間隔を変える。繰り返し再生で LLC の差を検出できるかを調べる対照実験。通常のアルバムでの効果は次の段階で確かめる。

- **共通条件**　44.1 kHz／16 bit、ステレオ整数 PCM の WAV を 2 本、各 15 秒ちょうど用意する。同じ 2 パスを交互に 12 組登録し、奇数 ID は X、偶数 ID は Y とする。両条件とも最初の 24 曲は ID 1〜24 の順で再生し、集計から外す。
- **L（長い間隔）**　続けて 1〜24 を順に 4 周。再び同じ領域を読むまでに 24 曲分の PCM をたどる。
- **S（短い間隔）**　続けて 1・2 を 4 周、3・4 を 4 周と進み、23・24 まで繰り返す。各組の反復では 2 曲分で同じ領域に戻る。

両方とも X・Y の順で計 120 曲、音源時間 30 分、各 ID は 5 回、保持量は 63,504,000 バイト。短い反復の 2 曲分は 5,292,000 バイト。この 2 つの容量の間に対象 LLC がある機種で始める。範囲外なら音源長や ID 数を事前に調整し、両条件の再生順・量と上限 256 曲を再確認する。容量だけでヒットは保証できない。

### 入力の作成と実行

リポジトリ直下で、手元の WAV のパスを指定する。次の例は新しい `target/cache-test/` にプレイリストと 2 つのキューを作る。既存のファイルは上書きしない。[開発環境](ubuntu.md)で `bash scripts/v7/build.sh` を実行し、[V7 のビルド](../scripts/v7/build.sh)で作った Host を使う。

```bash
python3 - /path/to/X.wav /path/to/Y.wav <<'PY'
import json, sys, wave
from pathlib import Path

paths = [Path(arg).resolve(strict=True) for arg in sys.argv[1:]]
assert len(paths) == 2 and paths[0] != paths[1]
for path in paths:
    with wave.open(str(path), "rb") as w:
        assert w.getparams()[:4] == (2, 2, 44100, 661500)
        assert w.getcomptype() == "NONE"
ids = list(range(1, 25))
short = [i for a in ids[::2] for i in [a, a + 1] * 4]
out = Path("target/cache-test")
out.mkdir(parents=True, exist_ok=False)
(out / "playlist.txt").write_text("".join(f"{p}\n" for p in paths * 12), encoding="utf-8")
for arm, tail in [("L", ids * 4), ("S", short)]:
    seq = ids + tail
    assert sorted(seq) == sorted(ids * 5)
    assert [i % 2 for i in seq] == [1, 0] * 60
    queue = {"tracks": [{"id": i, "durationMs": 15000} for i in seq], "index": 0}
    (out / f"{arm}.json").write_text(json.dumps(queue), encoding="utf-8")
PY
```

まず `null` でキューの受付と完走を確認する。実時間測定では、対応形式を確認した同じ `hw:` 出力を両条件に使う。D-100 を使う場合は[実機の接続確認](d100-validation.md#hardware-tests)を先に行い、試聴用の通常音源を使う。V5〜V7 の照合用カウンター PCM は実機に流さない。

```bash
AUDIOOS_MODE=standalone AUDIOOS_DEVICE=null AUDIOOS_ALSA_BUFFER_MS=80 \
  AUDIOOS_SOURCE_MODE=album AUDIOOS_PLAYLIST="$PWD/target/cache-test/playlist.txt" \
  target/v7/host/usr/bin/audioos-host
```

別端末でリポジトリ直下から次を実行する。`PUT` は先読みを受け付けると HTTP 202 を返す。`loading=true` の間は準備中。経過や終端を確認するには状態取得の `GET` だけを再実行する。次の試行は終端と解放を確認してから `L.json` を `S.json` に替えて行う。`null` は高速で終了するため、時間・キャッシュ・音質の評価には使わない。

```bash
curl -fsS -i -X PUT -H 'Content-Type: application/json' \
  --data-binary @target/cache-test/L.json http://127.0.0.1:8787/api/queue
curl -fsS http://127.0.0.1:8787/api/status
```

実時間試験では再生開始後の `sourceMode=album` と `memoryBytes=63504000` を確認する。両出力で終端の `trackId=24`、`elapsedMs=15000`、`failed=false`、`memoryBytes=0` を確認する。最終状態だけでは全 PCM 一致を証明できない。固定キットの `day` はこのキューを実行しない。

### V7-06　キューの動作確認（2027 年 1 月 2 日）

Linux x86-64、[V7 キット](https://github.com/apaapapapapa/audioos/actions/runs/53092692724)の Host（`fa7c50a935c9`）、80 ms で L・S を各 1 回確認した。上記の受付確認に加え、試験プロセス内だけで ALSA の file プラグインから FIFO に PCM を取り出し、出力先を null にした。照合専用の X・Y は各フレームを `(音源番号 << 24) | フレーム番号` の 4 バイト・リトルエンディアンで表したもの。音源番号は 0・1、フレーム番号は 0 始まり。実機には流さない。

両条件で再生中の保持量 63,504,000 バイト、終了後 0。各 79,380,000 フレーム（317,520,000 バイト）の出力は、入力 PCM をキュー順に連結した列と SHA-256 が一致した（`1ba475a8b8ba6ced5357655c48a7c1ebb7b9a2a2796eb143a52c169c190aa3a8`）。これはキューとデータの確認で、30 分間の実時間再生、PMU 測定、USB 出力、音質評価は未実施。

### 再生スレッドを測る

仮想 ALSA での自動試験には `bash scripts/p1/build.sh` と `python3 -B scripts/p1/bench.py probe` を使う。続けて `python3 -B scripts/p1/bench.py reuse` で L/S の 3 組を測る。測定器は再生 TID のイベントを外部から読み、各組の順序、PCM 全件、再生中の保持量、終了時の解放を検査する。実音源での手動調査には以下の手順を使う。

同じ環境で L と S を LS・SL・LS の 3 組、別日は SL・LS・SL の順に測る。`ps -T -p <Host の PID> -o tid,comm` で `playback` の TID を毎回確認する。以下は [`perf stat`](https://man7.org/linux/man-pages/man1/perf-stat.1.html) で 10 秒間の取得可否を試す例。

```bash
read -r -p 'playback TID > ' tid
perf stat -t "$tid" --timeout 10000 \
  -e cycles,instructions,cache-references,cache-misses,context-switches,cpu-migrations,page-faults
```

- **区間**　再生前から [SSE](../README.md#制御-api) に接続し、先読み完了後の曲順と開始通知を追う。25 曲目以降、各 8 曲のまとまりで 3〜8 曲目の同じ位置を比較する。S で ID ペアを初めて読む 2 曲を両条件から除くためである。例えば 27 曲目の開始 2 秒後から 10 秒間を測る。再オープンや先読みにまたがった標本は別記する。手動測定は動作確認に限る。自動試験では 1 試行につき 72 区間を記録し、仮想出力の消費開始時刻とサンプルレートから各区間の消費フレーム数を計算する。
- **主指標**　対象 CPU のイベント定義を確認し、再生スレッドで数えられる LLC 読み出しミスを PCM 100 万フレーム当たりで比較する。一般名の [`cache-misses` と `cache-references`](https://man7.org/linux/man-pages/man2/perf_event_open.2.html) は CPU ごとに意味が異なる。該当イベントを特定できない場合は参考値にとどめる。CPU 全体のイベントをスレッドに帰属させない。
- **副指標**　取得可能な L1D・L2 ミス、命令数、サイクル、CPU 移動、ページフォルト、温度、周波数を併記する。イベント名、計数対象、カウンター稼働率を保存し、多重化が大きければイベントを分けて再測定する。各曲の測定区間を独立の試行として扱わず、試行内の中央値と組ごとの S−L を残す。
- **解釈**　ID の順序、アドレス変換や他の処理の影響も受ける。差が出てもメモリの再利用間隔を変えた条件での関連に限る。キャッシュミスが減ったことや、音が良くなったことを設定名から推定しない。

## 3. 通常のアルバムで比較する

開発版の単体 Host で `AUDIOOS_SOURCE_MODE=album` を指定し、A は `AUDIOOS_PREFETCH=0`、B は `AUDIOOS_PREFETCH=1` で起動する。x86-64 と ARM64 の[読み出しヒント](../host-os/runtime/src/playback/hints.rs)を試す。`python3 -B scripts/p1/bench.py prefetch` は 4 形式の照合用音源で A/B を自動測定する。通常の楽曲を使う試聴は別に行う。

A は現行の `album`、B は同じビルドで次の PCM ブロックへの[プリフェッチヒント](https://gcc.gnu.org/projects/prefetch.html)だけを有効にする。対象はバッファ内の有効範囲に限る。CPU がヒントを採用する保証はない。コピー用の別バッファや専用スレッドは同時に追加しない。末尾の端数、停止、再開、曲送り時も PCM を変えない。

同じ機材で、複数の異なる曲を同じ順序で再生する。ALSA 周期・実バッファ長・供給単位・ログ・CPU 配置をそろえる。Pure Playback Mode は両方で無効にする。仮想出力で PCM 全件を照合し、[P1 の反復条件](playback-plan.md)で主指標、供給時間 p99.9・最大、最小残量、準備込みの CPU 時間と消費電力を比較する。実機のカウンター測定は仮想出力の照合負荷と分ける。

各日、同条件 A/A を先に 5 組測り、ばらつきを記録する。主指標の組差の中央値が A/A の最大絶対差を超えて同じ方向に 2 日間動いたかを確認する。通常の楽曲で効果が再現しない場合は標準設定を維持する。負荷や枯渇が悪化した場合は候補から外す。音質評価の前に候補と基準を固定し、変更版で該当する 8 時間試験を通す。

## 4. D-100 で音質を判定する（未実施）

通常の楽曲を用いる A/B を本試験とする。先に現行 Host で L/S の聴感差を調べる場合は、両条件の同じ曲順・同じ曲中区間を使い、反復再生に限る予備結果として別に残す。

実機 P0 で確認した USB 経路を使い、同じマスター、同じ区間、ケーブル、電源、フィルター、音量、暖機条件で A と B を比較する。カウンター収集や詳細トレースを外し、再生中の画面表示、曲間やロック時間の違いが手掛かりにならないようにする。[P5 の判定方法](d100-validation.md#p5-の判定)を 2 設定の比較に転用する。Nazaré との比較実績には算入しない。

1. **アナログ出力**　D-100 の XLR 左右で残留雑音、THD+N、側帯波を測る。無音と測定用信号は両設定で同一にし、測定帯域、窓関数、入力ゲインを固定する。同一設定の再接続 5 組以上の最大絶対差と差の拡張不確かさの大きい方を判定幅にする。各設定を各日 5 回以上、2 日間測り、項目ごとに中央値を比較する。
2. **識別と選好**　左右それぞれ 0.1 dB 以内にレベルを合わせる。試聴者と操作担当者に割り付けを隠して順序を無作為化し、固定した 16 回の ABX で 12 回以上正解、別の一対比較 16 組で B を 12 組以上選好することを基準とする。同等票は分母に残し、別日にも両方を満たすか確認する。試行途中で打ち切ったり、聴き分けやすかった曲だけを採用したりしない。
3. **結論**　カウンターだけの差は処理特性、XLR だけの差は測定上の差、ABX だけの成功は識別に限る。通常曲で主指標が改善し、耐久合格、測定上の悪化なし、識別・選好の両日再現がそろえば、この再生系と試聴者で B を採用する根拠とする。測定限界が不明、日ごとの不一致、必要な記録の欠落は保留。差を検出できなくても同一性は証明できない。

[試験記録](d100-validation.md#記録の残し方)には、各判定を別々に残す。アナログ測定と試聴に差があっても、CPU キャッシュが音質変化の唯一の原因とは断定しない。
