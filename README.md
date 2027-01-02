# AudioOS

iPad の Web アプリから操作する Linux 向けネットワークトランスポートです。**標準の Host は 1 台で USB DAC に出力できます。** 別の機器を DAC 専用にする場合は、同じ Host を Host 専用モードに切り替えます。

| Host の起動モード    | 音声の経路                         | DAC の接続先                                        |
| -------------------- | ---------------------------------- | --------------------------------------------------- |
| `standalone`（標準） | 再生エンジン → ALSA                | Host。Target の起動や音声用のネットワーク接続は不要 |
| `host-only`          | 再生エンジン → TCP → Target → ALSA | Target。Host はローカルの音声デバイスを開かない     |

出力先は起動時に固定します。変更する場合は再生を停止して Host を再起動します。指定先が使えない場合は再生を停止して画面にエラーを表示します。他のデバイスへの自動切り替えはありません。

## 対応範囲

- ローカルの RIFF WAV、非圧縮の整数 PCM（形式タグ 1）、ステレオ、16 / 24 / 32 bit、8〜768 kHz に対応します。24 bit は 3 バイト詰めです。指定した機器で元のフォーマットをそのまま再生できる必要があります。
- 出力には [ALSA の hw デバイス](https://www.alsa-project.org/alsa-doc/alsa-lib/pcm_plugins.html) を指定します。サンプルレート変換、ビット深度の変換、音量調整、ミキシングは行いません。再生前にアンプ側で音量を確認してください。
- 再生、一時停止、再開、停止、曲送りに対応します。一時停止では送信済みのフレームを再生し終えてから止まります。アルバム RAM では、同じ形式の曲をギャップレスでつなぐ設定を選べます。
- FLAC、DSD、WAVE_FORMAT_EXTENSIBLE、NAS の自動探索は未実装です。配布用アーカイブは既存の Linux に組み込む実行ファイルと設定です。[V3 の QEMU 用イメージ](docs/d100-validation.md#v3-buildroot)は検証用に別途ビルドします。

## Ubuntu で手元試験を始める

Ubuntu 24.04 以降の x86-64 / ARM64 で、リポジトリ直下から一般ユーザーで実行します。最初のコマンドは不足パッケージの導入と事前確認、次は約 16 秒の起動試験です。USB DAC は使いません。

```bash
bash scripts/ubuntu.sh test
python3 scripts/v5-v7/start.py boot
```

[Ubuntu の準備と実行手順](docs/ubuntu.md) ／ [V5〜V7 の試験一式](scripts/v5-v7/) ／ [オフライン用手順書](scripts/v5-v7/AudioOS_V5-V7_guide.html)

標準コースは `python3 scripts/v5-v7/start.py day` で開始します。V5 の 8 時間連続試験を含みます。V7 は `python3 scripts/v5-v7/start.py v7-all` でアルバム RAM → 1 曲 RAM → 逐次を各 8 時間、計 24 時間分まとめて実行できます。準備と集計にかかる時間は別です。

## 開発環境

Ubuntu では `bash scripts/ubuntu.sh dev` でツールと依存関係を準備し、作業する端末ごとに `source .audioos/env.sh` を実行します。QEMU、Buildroot、ブラウザ試験などの追加機能は [Ubuntu の準備と実行手順](docs/ubuntu.md) を参照してください。

Linux 上で Rust（[rust-toolchain.toml](rust-toolchain.toml)）、Node.js（[.node-version](.node-version)）、pnpm（[package.json](package.json)）を使用します。Debian / Ubuntu の例です。

```sh
sudo apt-get install build-essential pkg-config libasound2-dev alsa-utils
pnpm install --frozen-lockfile
aplay -l
```

### 1 台で再生する

`aplay -l` で確認したカード識別子とデバイス番号を使います。以下の `USB` と音源パスは例です。デバイスの指定は必須です。

```sh
AUDIOOS_DEVICE=hw:CARD=USB,DEV=0 pnpm host /srv/music/album/*.wav
```

Host が起動したら別のターミナルで `pnpm dev` を実行し、表示された URL から選曲します。自動再生はしません。画面に `STANDALONE` と表示されます。

#### 単体構成で ALSA の出力バッファを長くする場合

標準の目標値は 80 ms です。スケジューリングの遅れが大きい環境を試すときだけ、Host の起動時に `AUDIOOS_ALSA_BUFFER_MS=500` を指定できます。出力は引き続き約 20 ms 単位です。192 kHz / 24 bit ステレオの場合、500 ms 分の出力データは 576,000 バイトです。音源の先読み範囲は下記の再生方式で独立に選びます。

```sh
AUDIOOS_ALSA_BUFFER_MS=500 AUDIOOS_DEVICE=hw:CARD=USB,DEV=0 pnpm host /srv/music/album/*.wav
```

500 ms を選ぶと、その長さを確保できない機器では再生に失敗します。出力バッファが満たされてから再生を開始するため、表示位置が実際の出力より先行し、一時停止時は書き込み済みの音声が最大約 0.5 秒流れ続ける場合があります。変数を外すか `80` に戻して再起動すると標準動作に戻ります。Host 専用モードではこの変数を設定しないでください。Target の設定には影響しません。

### 2 台で再生する

下の例では Host が `192.168.50.1`、Target が `192.168.50.2` です。通信は認証・暗号化されないため、信頼できる専用 LAN 内で使用してください。Target は待ち受けるインターフェースと、接続を許す Host の IP を明示します。送信元 IP の照合だけでは認証になりません。

最初に DAC をつないだ Target で実行します。

```sh
AUDIOOS_LISTEN=192.168.50.2:8788 AUDIOOS_HOST_IP=192.168.50.1 \
  AUDIOOS_DEVICE=hw:CARD=USB,DEV=0 pnpm target
```

次に Host で実行します。Host の環境から `AUDIOOS_DEVICE` は外しておきます。

```sh
AUDIOOS_MODE=host-only AUDIOOS_TARGET_ADDR=192.168.50.2:8788 \
  pnpm host /srv/music/album/*.wav
```

操作方法は 1 台構成と共通で、画面に `HOST ONLY` と表示されます。同じ PC で試す場合は `AUDIOOS_DEVICE=null pnpm target` を起動し、Host 側に `AUDIOOS_TARGET_ADDR=127.0.0.1:8788` を指定します。`null` は無音のテスト用で、実時間より早く再生が完了します。

### 音源の指定

Host に再生順で 1〜256 個の WAV ファイルを渡します。起動引数の代わりに `AUDIOOS_PLAYLIST=/srv/audioos/playlist.txt` も使えます。UTF-8 のテキストで 1 行に 1 パス、相対パスの基準はリストのあるディレクトリです。リストを変更したら Host を再起動します。

Host は指定されたファイルのヘッダーを起動時に確認し、曲 ID、拡張子を除いたファイル名、長さを接続時に PWA へ渡します。検索は iPad 内で行い、直近の曲目は IndexedDB に保存します。音声データやファイルパスはブラウザーに送信しません。

### 再生方式を選ぶ（V6）

Web 画面の「再生方式」で切り替えます。先読み中・再生中・一時停止中は、停止ボタンを押してから変更します。再起動時の初期値は Host の `AUDIOOS_SOURCE_MODE` で指定できます。単体・Host 専用の両方で使えます。

| 画面              | 設定値              | Host が音源を読むタイミング                                                                               |
| ----------------- | ------------------- | --------------------------------------------------------------------------------------------------------- |
| 逐次再生          | `streaming`（標準） | 約 20 ms 分ずつ再生しながら読む                                                                           |
| 1 曲を RAM に     | `track`             | 各曲の出力を開く前に、その曲の PCM 全体を読む。次の曲を読む間は曲間が延びる                               |
| アルバムを RAM に | `album`             | 最初の出力を開く前に再生キュー全体を読む。途中の曲を指定しても全曲を対象とし、同じ ID は 1 回だけ保持する |

アルバムの単位はキューです。Web から選曲すると、検索中でも登録済みの全曲がキューに入ります。アルバムごとに再生したい場合は Host にそのアルバムだけを渡してください。

```sh
AUDIOOS_SOURCE_MODE=album AUDIOOS_MEMORY_MIB=1024 AUDIOOS_GAPLESS=1 \
  AUDIOOS_DEVICE=hw:CARD=USB,DEV=0 pnpm host /srv/music/album/*.wav
```

- `AUDIOOS_MEMORY_MIB` は PCM の容量上限（既定 1,024 MiB、正の整数）です。曲単位では各曲、アルバム単位では異なる ID の合計を確認します。超過時はキューを拒否し、再生方式を自動変更しません。44.1 kHz／16 bit ステレオの 60 分は約 606 MiB、192 kHz／24 bit の 60 分は約 3,955 MiB です。OS や他の処理のための空きを残してください。
- 一時停止中は保持し、再開時に音源を読み直しません。アルバム内の選曲も同じキューなら保持します。停止、再生終了、読込・出力失敗、別キューへの切替で解放します。RAM は通常のプロセスメモリで、ページの固定やスワップの無効化は行いません。
- RAM に読み込むのは Host です。Host 専用モードの Target には従来どおり PCM を順次送信します。
- `AUDIOOS_GAPLESS=1` で、アルバム RAM の同一サンプルレート・ビット深度の曲を曲順どおりに再生するとき、単体・Host 専用ともに出力を維持します。既定は `0` です。形式変更、手動選曲、一時停止後の再開では出力を開き直します。音源に含まれる無音はそのまま再生します。逐次・1 曲 RAM の動作は変わりません。

### Pure Playback Mode（試験機能）

単体 Host で「アルバムをRAMに」を選び、停止中に **Pure Playback Mode** を有効にします。曲間で使う位置カウンターを先に用意し、再生記録はメモリ内に保持します。通常のアルバム RAM に戻すには停止して Pure を無効にしてください。起動時は `AUDIOOS_SOURCE_MODE=album AUDIOOS_PURE_PLAYBACK=1` でも指定できます。既定は無効です。

CPU プリフェッチ、PCM ページ固定、[再生スレッドの CPU 固定と USB IRQ の一時変更](docs/p1-placement.md)はそれぞれ独立した比較用設定です。[P1 の実行手順と I/O 分析](docs/p1-measurements.md)を参照してください。`v7-all` の実行中は同じ PC で測定やビルドを行わないでください。

### デバイスや音源が手元にない場合

- `pnpm demo` または従来の `pnpm transport` で無音のシミュレーターを起動できます。デモの曲目と再生時計だけを使用します。別のターミナルで `pnpm dev` を実行してください。
- デバイス未設定の `pnpm target` はループバック限定の診断モードです。`pnpm check:target` で 4,096 バイトの疎通テストを実行できます。これは音声のテストとは独立しています。

## パッケージ構成

| パッケージ                       | 担当                                                                           |
| -------------------------------- | ------------------------------------------------------------------------------ |
| [Host OS](host-os/)              | Axum 制御 API、SSE、再生スレッド、出力先の選択                                 |
| [Target OS](target-os/)          | 指定した Host から PCM を受信して出力。Web サーバー、楽曲 DB、キューを持たない |
| [再生エンジン](playback-engine/) | WAV 検証、PCM フレーム単位のシーク、デモの再生時計。Rust 標準ライブラリのみ    |
| [音声出力](audio-output/)        | Host と Target が共用する ALSA 出力、PCM 転送。ALSA 部分はビルド時に除外可能   |
| [コントローラー](web/)           | iPad 向け PWA。SolidJS、Vite+、IndexedDB。どちらの OS アーカイブにも含まない   |

2 台構成では、出力の開始と再開ごとに TCP 接続を開きます。Host は `AOS1`、サンプルレート（u32）、ビット深度（u16）を送り、続けてフレーム数（u16）とステレオ PCM を送ります。制御値はビッグエンディアン、音声はリトルエンディアンです。ブロックは最大 8,192 フレームで、Target は書き込みを受け付けるごとに 1 バイトの応答を順番に返します。

Host は応答待ちの間に次の 1 ブロックまで送ります。未確認の上限は 2 ブロック（48 kHz で計 40 ms）です。ギャップレスの曲境界では前曲の最終ブロックの応答後に、接続を維持したまま次曲へ進みます。出力の終端と一時停止では最後の音声データの応答を確認してから、フレーム数 0 の終了要求を送り、残りの再生が終わるまで待ちます。通信や OS の処理が長く止まると、音切れが起こり得ます。

## Linux 用パッケージと systemd

| コマンド                 | 成果物                                           |
| ------------------------ | ------------------------------------------------ |
| `pnpm package:host`      | 2 モードを切り替えられる Host（標準）            |
| `pnpm package:host-only` | ローカル ALSA 依存を完全に外した Host 専用ビルド |
| `pnpm package:target`    | Target                                           |
| `pnpm build:engine`      | 再生エンジン単体の Rust ライブラリ               |
| `pnpm build`             | PWA の静的ファイル                               |

Linux、Bash、GNU tar、gzip を使用します。Rust 側だけなら `bash scripts/package-os.sh host`、`host-only`、`target` でもビルドできます。x86-64 と ARM64 の各 Linux 上でネイティブビルドを検証します。クロスビルドには対象アーキテクチャ用のリンカーと、ALSA を使用する場合は対象の libasound と pkg-config 設定が必要です。

`target/os/<種類>-os-<triple>.tar.gz` に実行ファイル、サービス定義、設定例が入ります。ビルド処理はシステムにインストールしません。

1. 対応する Linux のルートにアーカイブの内容を配置します。ALSA を使用する環境には libasound、DAC のドライバー、デバイスへのアクセス権を持つ `audio` グループが必要です。
2. [Host の設定例](host-os/overlay/etc/audioos/host.env.example) または [Target の設定例](target-os/overlay/etc/audioos/target.env.example) を編集して `/etc/audioos/host.env` または `/etc/audioos/target.env` に保存します。Host 専用ビルドでは必ず `host-only` を選択します。音源はサービスから読み取れる場所に置きます。`ProtectHome=yes` のためホームディレクトリは使えません。
3. `sudo systemctl daemon-reload` の後、`sudo systemctl enable --now audioos-host` または `sudo systemctl enable --now audioos-target` を実行します。設定変更後は該当サービスを再起動します。

## PWA の確認

API を起動したまま、開発サーバーとは別のポートで本番ビルドを確認できます。

```sh
pnpm build
pnpm preview
```

本番ビルドでのみ Service Worker を登録します。初回読み込み後はオフラインでも画面を開いて曲名を検索できます。再生操作には制御 API への接続が必要です。キャッシュ対象は画面の静的ファイルに限定し、`/api/` は対象外です。

iPad で使う場合は、信頼できる LAN 内で `web/dist/` を HTTPS サイトのルートに配信し、同一オリジンの `/api/` を制御 API へ転送します。SSE の応答はバッファリングせずに中継します。Safari からホーム画面に追加できます。

Host の制御 API は `127.0.0.1:8787` で待ち受けます。認証は未実装です。外部へ公開せず、別端末からの利用時は API と同一ホストのリバースプロキシ等でアクセスを制限してください。

## 制御 API

| リクエスト          | 動作                                                                             |
| ------------------- | -------------------------------------------------------------------------------- |
| `GET /api/status`   | モード、現在の曲 ID、経過時間、長さ、再生状態、失敗の有無を取得                  |
| `GET /api/events`   | 接続時、操作時、曲の境界で状態を通知。定期ポーリングは行わない                   |
| `PUT /api/queue`    | キューを置き換え、0 始まりの `index` から開始                                    |
| `PUT /api/source`   | 停止中に JSON 文字列の `"streaming"`、`"track"`、`"album"` を指定                |
| `POST /api/command` | JSON 文字列の `"play"`、`"pause"`、`"stop"` を受け取る。停止時はキュー先頭に戻る |

単体 Host では `PUT /api/pure` に JSON の `true` または `false` を送って Pure を切り替えます。アルバム RAM を選択して停止中の場合に限り、プリフェッチとの併用はできません。状態の `purePlayback`、`prefetch`、`lockPcm` で指定を確認できます。`GET /api/pure` は最後に終了した Pure セッションの記録を返します。終了記録がなければ `null` です。

状態の `mode` は `standalone`、`host-only`、`demo` のいずれかです。音声出力の開始に失敗した場合は HTTP 502、再生中の失敗は SSE と状態の `failed: true` で通知します。実再生では SSE の接続時に `tracks` が付きます。

実再生の `sourceMode` は再生方式、`memoryBytes` は先読み済みの PCM 容量、`memoryLimitBytes` は上限です。先読みを伴う再生指示は HTTP 202（`loading: true`、`playing: false`）で受け付け、出力開始または失敗を SSE で通知します。先読み中の停止は次の読み込み区切りで処理します。読み込み中の OS の待ちは中断できません。不適切なタイミングでの変更は HTTP 409、容量超過は HTTP 413 です。デモでは方式を変更できません。

実再生の `elapsedMs` は、ALSA への書き込みが完了した位置、または Target が受領を確認した位置です。読み出しや応答を待っている間は進みません。操作画面は通知の間を端末の時計で補間し、再接続時に Host の値に合わせます。DAC から音が出た時刻は測定していません。

更新系リクエストは `Content-Type: application/json` を指定します。キューは 1〜256 曲、各曲の長さは 1〜86,400,000 ミリ秒です。実再生ではリストの先頭から 1 始まりの ID で選曲し、長さは WAV の実フレーム数から決まります。次の例をデモで実行すると 10 秒後に曲が切り替わります。

```json
{
  "tracks": [
    { "id": 1, "durationMs": 10000 },
    { "id": 2, "durationMs": 20000 }
  ],
  "index": 0
}
```

## テストとビルド

[D-100 用 USB トランスポートの試作・評価計画](docs/d100-validation.md) に、実機を使わない試験（V1〜V5）、メモリ再生の検証（V6）、再生方式の負荷と耐久性の比較（V7）、Raspberry Pi 5 の購入条件、実機での測定と比較試聴（P0〜P5）をまとめています。

[次の開発と試験](docs/playback-plan.md)では、V7 の方式別 8 時間試験、開発優先度 P0〜P2、Pure Playback Mode の対象と制約を扱います。[CPU キャッシュの検証手順](docs/cpu-cache.md)では、現行のアルバム RAM で始められる予備試験と、D-100 の出力測定・ブラインド試聴を分けています。

```sh
pnpm check
pnpm test
pnpm build
cargo fmt --all --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
uv run --locked --group lint bash scripts/lint.sh
bash scripts/check-packages.sh
```

Vite+（oxlint と oxfmt）で整形・Lint・型を、stylelint で CSS を確認し、Vitest で検索とキューの変換を検証します。ビルド時に配信ファイルの gzip 圧縮後の合計が JS 50,000 バイト（Service Worker 込み）、CSS 15,000 バイトを超えると失敗します。Rust 側では、再生時刻の遷移、不正なキューの拒否、待機時の通知を検証します。

`lint.sh` は Rust と Web 以外の言語を確認します。末尾に `--fix` を付けると、整形と自動修正を適用してから確認します。ツールの版は [pyproject.toml](pyproject.toml) と [uv.lock](uv.lock) で固定します。`scripts/v5-v7/` は SHA-256 で照合する固定キットのため対象外です。

| 言語           | Lint・型   | 整形           |
| -------------- | ---------- | -------------- |
| Python         | ruff、mypy | ruff format    |
| Bash           | shellcheck | shfmt          |
| C              | clang-tidy | clang-format   |
| GitHub Actions | actionlint | oxfmt（Vite+） |

`check-packages.sh` は Linux、Python 3.10 以降、binutils、`systemd-analyze` を使います。ポート 8787 と 8788 を空けてください。3 種類のアーカイブを展開し、各サービス定義と依存関係を確認します。単体と Host・Target 分離で 44.1 / 16、48 / 16、96 / 24、192 / 24 と追加の 192 / 32（kHz / bit）を照合します。仮想 ALSA が受けた形式と PCM、一時停止・再開、非対応 WAV の拒否、出力先不通時の停止を検証します。実機の USB 伝送やアナログ出力は検証対象外です。

### QEMU で ARM64 の再生環境を確認する（V2）

[準備と判定方法](docs/d100-validation.md#v2-qemu)に従い、Linux で次を実行します。実機の音声デバイスを使わず、ゲスト内の V1 と仮想 USB の切断・再接続を試します。

```sh
bash scripts/v2/build.sh
python3 scripts/v2/run.py --boots 3
```

### Buildroot で Host・Target の起動と復旧を確認する（V3）

[ビルド手順と判定方法](docs/d100-validation.md#v3-buildroot)に従い、ARM64 の Linux と各役割の ext4 を作ります。基準版、新版、保存した基準版の順に計 6 回起動し、systemd の自動起動と仮想 ALSA の PCM を照合します。[GitHub Actions](.github/workflows/v3.yml) でも実行できます。ゲストは検査後に自動終了します。Pi 5 への書き込みや実機 DAC の再生には使えません。

### 仮想 LAN で操作画面の再接続と通信障害を確認する（V4）

[操作画面の試験](.github/workflows/v4-browser.yml)では、縦画面で再生操作と障害復旧を試し、横画面でブラウザだけを実時間で 30 分間オフラインにします。[通信試験](.github/workflows/v4-network.yml)では、片方向 20 ms の遅延、1% の損失、Target 停止、音源共有の切断を個別に再現します。どちらも GitHub Actions から手動実行できます。通常の CI でも、Target の応答待ちで再生位置が進まないことを両 CPU アーキテクチャで確認します。

[再現手順と実測値](docs/d100-validation.md#v4-lan)には、すべての PCM が届いたかに加え、遅延や損失を加えた 5 分間の進み方を記録しています。追加の `clock` 試験では 16 KiB の FIFO から 10 ms ごとに 480 フレームを読み、供給不足を検出します。

### 単体構成で実時間の耐久性を確認する（V5）

[試験手順と実測値](docs/d100-validation.md#v5-standalone)に従い、Linux 上の配布用 Host を仮想 ALSA に接続します。次のコマンドで、常用 4 形式の PCM を実時間で照合し、同形式の再オープン 100 回と異レート切替 50 回を試します。実機の DAC は使いません。

```sh
bash scripts/v5/build.sh
python3 -B scripts/v5/test_run.py
python3 -B scripts/v5/run.py switch
```

[GitHub Actions](.github/workflows/v5.yml) は両バッファ設定の切替試験と、CPU 配置、出力バッファ長を個別に変える比較を実行します。8 時間試験は連続稼働できる Linux で `python3 -B scripts/v5/run.py endurance` を実行します。500 ms の検証時は末尾に `--buffer-ms 500` を付けます。短時間の結果だけで V5 を合格にはしません。

ビルドを省く場合は [Linux 向けの試験一式](https://github.com/apaapapapapa/audioos/actions/runs/52987918683) から x86-64 版または ARM64 版を取得し、展開先で `python3 run-v5.py` を実行します。[実行条件と結果 ZIP の確認方法](scripts/v5-kit/README.md)を参照してください。

### メモリ再生を検証する（V6）

`bash scripts/check-packages.sh` が 3 方式で通常再生と一時停止・再開の PCM を照合し、音源を読めなくしたときの挙動と容量超過も検証します。[タッチ操作の試験](.github/workflows/v6.yml)では、配布用 Host 専用版と Target をループバック接続し、選択・停止・画面の再接続・先読み後の曲移動を確認します。いずれも V5 の 8 時間試験とは別に判定します。

[開発優先度 P0 の回帰試験](docs/playback-plan.md)も同じコマンドに含まれます。アルバム交換 100 回の記録は `target/p0/swaps.jsonl`、同形式の 100 境界と異レートの再オープンの記録は `target/p0/gapless.jsonl` に出力します。

### 再生方式の負荷と耐久性を比較する（V7）

[試験条件と測定結果](docs/d100-validation.md#v7-comparison)に従い、単体 Host の出力を 80 ms に固定し、逐次・1 曲・アルバムの 3 方式を比べます。準備と再生を曲ごとに分け、CPU、RSS、論理読み出し、ディスク I/O、通信量、割り込み、コンテキストスイッチを記録します。Linux では次の手順で予備比較まで実行できます。

```sh
bash scripts/v7/build.sh
python3 -B scripts/v7/test_v7.py
python3 -B scripts/v7/run_v7.py pilot
```

[GitHub Actions](.github/workflows/v7.yml) では x86-64 と ARM64 の試験一式を作成します。手動実行で `compare` を選ぶと各 30 分 × 3 方式を 3 組、同じ x86-64 ランナーで順番に測ります。方式別の 8 時間連続試験には[試験一式の実行手順](scripts/v7/README.md)を使ってください。V5 と同じ TCP 8787 を使うため、同じ端末で両試験を同時に動かすことはできません。

## バージョン管理

[CI and release](.github/workflows/ci.yml) は Pull Request と `main` への push で Web と Rust の検証を並列実行します。`main` への push で両方が成功すると [semantic-release](release.config.mjs) が前回のタグ以降のコミットを解析します。

| コミットの例                                                  | リリースへの影響 |
| ------------------------------------------------------------- | ---------------- |
| `fix: restore playback position`、`perf: reduce idle wakeups` | パッチ           |
| `feat: support FLAC playback`                                 | マイナー         |
| 本文の独立した段落に `BREAKING CHANGE: ...`                   | メジャー         |
| `chore:`、`refactor:`、`docs:`、`test:`、`ci:` のみ           | 発行なし         |

初回のリリース対象変更は `v1.0.0` になります。Squash merge の場合は最終コミットのメッセージに上記の形式を使います。リポジトリ全体で Git タグ `vX.Y.Z` と GitHub Releases を共有します。Cargo の `0.0.0` は非公開クレート用の固定値です。npm や crates.io へのパッケージ公開、バージョン更新コミットは行いません。

### ツールと OS のバージョンを更新する

npm、Cargo、Node.js、Python（[uv](pyproject.toml)）、GitHub Actions は [Renovate](renovate.json) が各定義ファイルを更新します。それ以外のバージョンは [scripts/versions.env](scripts/versions.env) にまとめ、スクリプトと CI はこのファイルを読みます。別の場所に直接書くと CI が失敗します。

| 対象                                               | 更新方法                                                              |
| -------------------------------------------------- | --------------------------------------------------------------------- |
| Playwright、fnm、GitHub Actions の Ubuntu          | Renovate の PR を確認し、該当するワークフローを手動実行してからマージ |
| Buildroot、Linux カーネル、V2 の Debian パッケージ | 次のコマンドでバージョンとハッシュを更新                              |

```sh
python3 scripts/update-versions.py                # 更新の有無だけを表示
python3 scripts/update-versions.py --write        # すべて更新
python3 scripts/update-versions.py --write linux  # 対象を指定（buildroot / linux / debian）
```

Linux は指定中の系列（例: 6.18.x）の最新版を選びます。系列を変えるときは `LINUX_VERSION` を `7.0` のように書き換え、[カーネル設定](scripts/v3/linux.config)も確認してから実行します。Debian の署名の確認には `debian-archive-keyring` と `gpgv` が必要です。更新後は [V2](.github/workflows/v2.yml) と [V3](.github/workflows/v3.yml) を変更したブランチで手動実行して確認します。
