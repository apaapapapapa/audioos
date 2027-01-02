# D-100 用 USB トランスポートの試作・評価計画

**2027 年 1 月 2 日現在、V1〜V5 と [V6 の機能試験](#v6-memory)に合格。[V7](#v7-comparison) の方式別 8 時間試験は未完了。** [V5](#v5-standalone) は手元の x86-64 で標準 80 ms の切替と 8 時間を完走した。V7 は 1 月 1 日までの予備比較 27 回・本比較 9 回に加え、手元で予備比較 9 回と RAM 方式ごとの 8 分を確認した。標準は逐次再生、80 ms、CPU 固定なしを維持する。

[V4 の通信・操作試験](#v4-lan)ではすべての PCM が一致した。片方向 20 ms の遅延を加えたときの 5 分後の差は、v1.0.1 の約 1.83 秒から v1.0.2 の約 11 ms に縮まった。

**次の開発**　[開発優先度 P0〜P2 と Pure Playback Mode](playback-plan.md) に V7 の耐久試験と改善の順序を、[CPU キャッシュの比較試験](cpu-cache.md) に RAM 先読みの次に調べる仮説と、D-100 で音質を判定する手順を記す。開発の優先度と、下記の実機試験の段階は別に管理する。

**実機の進捗**　P0〜P5 は未評価。仮想試験 V1〜V5 の追加機材費は 0 円。実機 P0 に進める。手持ちの PC と LUXMAN D-100 CENTENNIAL を USB 直結し、Linux で再生できる形式と測定の基準を確認してから Raspberry Pi 5 を発注する。

## V1-02　2026 年 12 月 31 日の再生試験

[実装 e9e0789](https://github.com/apaapapapapa/audioos/commit/e9e078974c2eb322b910008d2e3eba856b0e439a) に続き、[8903366 の CI](https://github.com/apaapapapapa/audioos/actions/runs/52922701838) で [Ubuntu 24.04 x86-64](https://github.com/apaapapapapa/audioos/actions/runs/52922701838/job/163846383646) と [Ubuntu 24.04 ARM64](https://github.com/apaapapapapa/audioos/actions/runs/52922701838/job/163846383639) が合格した。各 CPU で Rust 12 件とパッケージ試験を実行。Web の 4 件、整形・型検査、ビルドも成功した。

| 曲 ID | ステレオ PCM             | ALSA 実形式 | x86-64 単体／分離 | ARM64 単体／分離 |
| ----- | ------------------------ | ----------- | ----------------- | ---------------- |
| 1     | 44.1 kHz / 16 bit        | S16_LE      | 一致／一致        | 一致／一致       |
| 2     | 48 kHz / 16 bit          | S16_LE      | 一致／一致        | 一致／一致       |
| 3     | 96 kHz / 24 bit          | S24_3LE     | 一致／一致        | 一致／一致       |
| 4     | 192 kHz / 24 bit         | S24_3LE     | 一致／一致        | 一致／一致       |
| 5     | 192 kHz / 32 bit（追加） | S32_LE      | 一致／一致        | 一致／一致       |

- **照合**　各曲 32,771 フレーム。レートとビット深度でファイル名を区別し、曲 ID・長さも検証する。単体、標準 Host の分離モード、ALSA を含まない Host 専用版の 3 構成で、通常再生と一時停止・再開を各 1 回照合した。2 CPU × 3 構成 × 5 形式 × 2 通りの計 60 回（常用 48、追加 12）で左右の入れ替え、不一致、欠落、重複は各 0。分離時は同一マシン内の TCP を使った。
- **異常系**　8 bit WAV は両モードで起動時に拒否。単体側の ALSA 不通、Target 側の ALSA 不通、Target 停止の 3 条件で HTTP 502、`failed=true`、`playing=false` を確認し、代替出力への書き込みはなかった。
- **以前の結果**　[初回 CI](https://github.com/apaapapapapa/audioos/actions/runs/52053863452) の対象は 44.1 / 16、96 / 24、192 / 32。仮想 ALSA 単独での同形式再オープン 100 回と異レート切替 50 回は補助記録。その後の実時間試験は [V5](#v5-standalone) に記録。P2 の曲間連結は未評価。

### V1 の再現手順

Linux 上のリポジトリ直下で、[Rust ツールチェーン](../rust-toolchain.toml)、ALSA 開発ファイル、pkg-config、ビルドツール、Python 3.10 以降、binutils、systemd-analyze を用意し、TCP ポート 8787 と 8788 を空ける。

```sh
cargo test --workspace --locked
bash scripts/check-packages.sh
```

[パッケージ試験](../scripts/check-packages.sh) は Host、Target、Host 専用版をビルドし、専用の ALSA 設定で出力をファイルに捕捉する。ログの `ALSA captured identical`、`all frames preserved`、`offline Target` と終了コードを確認する。各アーキテクチャで実行し、[CI](../.github/workflows/ci.yml) の実行 URL と対象コミットを残す。このコマンドで V2 以降の試験は実行されない。

## V2 QEMU

[ゲストの構築](../scripts/v2/build.sh)と[起動試験](../scripts/v2/run.py)は Linux 上の一般ユーザーで実行する。Windows 11 では WSL2 の Linux 側にリポジトリを置く。仮想化支援機能、USB 実機、ホストの音声出力は不要。初回ビルド時は Rust と Debian の配布元に接続する。

### 再現手順

x86-64 の Debian / Ubuntu で Rust を rustup から導入済みの場合、リポジトリ直下で以下を実行する。管理者権限は開発ツールの導入時だけ使う。

```sh
sudo apt-get update
sudo apt-get install -y --no-install-recommends \
  build-essential curl ca-certificates pkg-config binutils python3 cpio kmod xz-utils \
  gcc-aarch64-linux-gnu libc6-dev-arm64-cross qemu-system-arm
rustup target add aarch64-unknown-linux-gnu
bash scripts/v2/build.sh
python3 scripts/v2/run.py --boots 3
```

- ビルド時に [Debian 13 パッケージの一覧](../scripts/v2/packages.sha256)と SHA-256 を照合し、カーネル、USB ドライバー、Python、ALSA、3 種類の AudioOS アーカイブを用意する。出力先は `target/v2/`。ソースや試験を変更したら再ビルドする。
- `--boots` を省くと起動確認 1 回。判定には `--boots 3` を使う。起動前に `Image` と `initramfs.cpio.gz` のチェックサムを検証し、毎回新規の QEMU プロセスを起動する。仮想マシンには外部 NIC も永続ディスクも接続しない。
- [ゲスト内の試験](../scripts/v2/guest.py)は配布アーカイブの実行ファイルを起動する。V1 の全件を通した後、仮想 USB の `hw:0,0` を開き、`/proc/asound` で実形式と RUNNING を確認。QMP で再生中の機器を取り外し、`failed=true` と停止を確認する。再接続後は停止状態を確認してから、もう一度指示して 2 秒分の無音 PCM を最後まで再生する。
- 各 `target/v2/boot-N.log` に起動引数と結果が残る。順に `AUDIOOS_V1_PASS`、`AUDIOOS_UNPLUG`、`AUDIOOS_REPLUG`、`AUDIOOS_V2_PASS` が出て、3 回とも正常終了したら合格。失敗時は 0 以外で終了する。再実行で同番号のログが上書きされるので、比較時は先に保管する。
- GitHub では [V2 ARM64 guest](https://github.com/apaapapapapa/audioos/actions/workflows/v2.yml) の「Run workflow」で再試験できる。`scripts/v2/`、ゲスト内で使う `scripts/check-playback.py` と `scripts/v5/clock.c`、または V2 ワークフローの変更を main に反映したときも実行する。

### V2 の試験記録　2026 年 12 月 31 日

**V2-03／最終判定　合格。** [ae82226](https://github.com/apaapapapapa/audioos/commit/ae822260ae6279298a66705a96c24cbf244c9d05) で仮想乱数デバイスと起動時の進捗ログを追加した。両環境で独立起動 3 回すべてに成功。毎回、配布版サービスの起動、V1 の PCM 照合 30 件、異常系、仮想 USB の切断通知・停止と再接続後の再生完了を確認した。USB は単体モードの 48 kHz / 16 bit / 2 ch が対象。時間は QEMU 起動から検査と終了処理までの実経過時間。

| 環境                                                                                                                       | 1 回目  | 2 回目  | 3 回目  | 判定     |
| -------------------------------------------------------------------------------------------------------------------------- | ------- | ------- | ------- | -------- |
| [GitHub Actions の起動ログ](https://github.com/apaapapapapa/audioos/actions/runs/52924525559/job/163852326547)・QEMU 8.2.2 | 12.3 秒 | 12.6 秒 | 12.5 秒 | 3/3 合格 |
| 開発環境・QEMU 10.0.13                                                                                                     | 32.0 秒 | 37.6 秒 | 36.1 秒 | 3/3 合格 |

同じ版の [Web・Rust の CI](https://github.com/apaapapapapa/audioos/actions/runs/52924525633) も成功。起動制限は 1 回 180 秒で据え置いた。初回のタイムアウトは再発していない。修正前の乱数初期化状態は不明で、原因は確定できない。

#### 試験条件と変更点

[初回実装 968970f](https://github.com/apaapapapapa/audioos/commit/968970fa7c4785d5125f7d90811ede6bf79bc31e) の設定は QEMU `virt`、Cortex-A72 × 1、RAM 1,024 MiB、Debian Linux `6.12.117+deb13-arm64`。カーネル引数は `console=ttyAMA0 panic=1 quiet`。TCG の単一スレッドで `-icount shift=1,sleep=off` を使う。

- **V2-01／初期の切り分け**　2 vCPU、命令数による仮想時計の制御なしでは、再接続後の書き込みが一度 I/O エラーで停止した。別試行では完走しており、原因は未特定。CPU 数と仮想時計を同時に変更したため、どちらの効果かは判定しない。
- **V2-02／環境確認**　QEMU 10.0.13 で再構築後の 3 回すべてに合格（起動から終了まで 41.2、42.6、38.4 秒）。各回で仮想 ALSA の V1 に合格し、QEMU USB Audio の 48 kHz / 16 bit / 2 ch（S16_LE）で切断通知・停止・再接続後の再生完了を確認した。[GitHub の初回試験](https://github.com/apaapapapapa/audioos/actions/runs/52923888093) では QEMU 8.2.2 でカーネル起動後に 180 秒の制限に達した。

仮想 USB で確認した範囲は Linux の認識、再生状態と復旧動作まで。バイト一致を判定したのは仮想 ALSA のファイル出力。実時間での耐久性、Pi 5 の RP1、D-100 との互換性、アナログ出力と音質は未評価。Buildroot 専用イメージと systemd による自動起動は V3 で扱う。

## V3 Buildroot

[専用ワークフロー](../.github/workflows/v3.yml)で、ARM64 の Host 用・Target 用イメージを作り、基準版 → 新版 → 保存済みの基準版の順で試す。各版のカーネルとルートファイルシステムは別々の空のビルド先で作る。2 役を同時に動かすネットワーク試験は V4 で扱う。

### 再現手順

x86-64 の Ubuntu 24.04 で rustup を導入し、空白を含まない Linux ファイルシステム上のパスにチェックアウトする。ビルドと起動は一般ユーザーで行う。以前の `target/v3/` があれば先に別名で保管する。既存のイメージを上書きする操作は含めていない。

```sh
sudo apt-get update
sudo apt-get install -y --no-install-recommends \
  build-essential bc bison ca-certificates cmake cpio curl file flex gawk libssl-dev \
  rsync unzip wget xz-utils python3 fakeroot e2fsprogs gcc-aarch64-linux-gnu \
  libc6-dev-arm64-cross pkg-config qemu-system-arm
rustup target add aarch64-unknown-linux-gnu
python3 -B scripts/v3/test_run.py

bash scripts/v3/base.sh
bash scripts/v3/images.sh baseline
mv target/v3/base target/v3/base-A

bash scripts/v3/base.sh
bash scripts/v3/images.sh candidate
python3 scripts/v3/run.py
```

- [OS のビルド](../scripts/v3/base.sh)は[バージョン定義](../scripts/versions.env)で指定した Buildroot の配布ファイルと取得したソースのハッシュを検証する。[Buildroot 設定](../scripts/v3/audioos_defconfig)と[カーネル設定](../scripts/v3/linux.config)から、同じ定義で指定した Linux と systemd、ALSA を用意する。USB Audio、xHCI、virtio のブロックデバイスと乱数デバイス、ext4 は組み込み必須。再ビルド時に再利用するのはソースのダウンロードキャッシュ。並列数は `JOBS` で指定できる。
- [イメージ作成](../scripts/v3/images.sh)は版ごとに空の Cargo 出力先を使い、[既存の配布手順](../scripts/package-os.sh)で両アーカイブを作る。クロスリンクに使う ALSA は V2 の SHA-256 一覧に固定し、ゲスト内では Buildroot のライブラリを使う。[ルートファイルシステム作成処理](../scripts/v3/rootfs.sh)が 128 MiB の ext4 に役割ごとの実行ファイル、配布用サービス、試験設定を入れる。
- [Host](../scripts/v3/host.env) は単体モードでローカル WAV を再生する。[Target](../scripts/v3/target.env) はゲスト内のループバックから実際の送信処理で渡された PCM を受け取る。各ゲストで該当役割のサービスだけを有効化する。[検査用ユニット](../scripts/v3/audioos-v3@.service)はサービスを起動せず、自動起動済み・有効・再起動 0 回を検査し、試験後に電源を切る。
- 初回の復旧用に、同一コミットから仮想 ALSA カード名の異なる 2 版を作る。基準版 A は `hw:V3A,0`、新版 B は `hw:V3B,0`。これは試験用の設定変更で、過去の正式リリースとの移行試験は含まない。起動時に外部 NIC と実音声出力を無効化し、ディスクの書き込みは一時領域に隔離する。
- [ゲスト内の照合](../scripts/v3/check.rs)は PID 1 が systemd であることと仮想 USB Audio の認識を確認する。V1 の整数 PCM を各 32,771 フレーム使い、仮想 ALSA が実際に開いたレート・形式・チャンネル数、全バイトを確認する。仮想 USB に対する再生中の抜き差しは V2 の試験。
- [起動と復旧](../scripts/v3/run.py)は、`target/v3/{baseline,candidate}/` に保存した `Image`、`host.ext4`、`target.ext4` と展開済み設定 2 点の SHA-256 を起動前後に照合する。各回の上限は 180 秒。復旧時には保存した A のカーネルとディスクをそのまま選び直し、初回のハッシュと比較する。全 6 起動と 30 件の照合に成功した場合だけ合格とする。
- 起動引数、識別情報とシリアル出力は `target/v3/logs/` に残る。GitHub Actions では `baseline` と `candidate` の成果物を 3 日、`boot-logs` を 30 日保存する。両版の成果物を同名の各ディレクトリに展開すれば、再ビルドせずに最後のコマンドを実行できる。再実行では同名のログが更新される。

### V3 の試験記録　2026 年 12 月 31 日

**V3-01／基準版の予備試験**　[ac6ec81 で作った OS](https://github.com/apaapapapapa/audioos/actions/runs/52927119192/job/163860785998) と [f39b1a5 の組み込み処理](https://github.com/apaapapapapa/audioos/tree/f39b1a5d2b2ab29706a703689988c1fc10862050/scripts/v3) を使用。手元の QEMU 10.0.13 では Host 47.3 秒、Target 49.5 秒で検査と終了まで完了した。各 5 形式が一致し、サービス再起動は 0 回。以下の最終判定の件数には含めない。

**誤判定の検査**　Host ディスクのコピーで 96 kHz / 24 bit の比較用 PCM の先頭を `03` から `02` に変え、コピー用のハッシュを再作成した。44.1 / 16 と 48 / 16 は一致し、96 / 24 で `PCM mismatch at 96000/24, 196626 bytes` を検出して不合格になった。元のディスクと設定はハッシュを再照合した。別途、[判定テスト](../scripts/v3/test_run.py)で一覧の欠落、イメージ差し替え、異なる役割や版のログ、不正なフレーム数、再起動を拒否することを確認した。

**V3-02／最終判定　合格。** [f39b1a5 の V3 試験](https://github.com/apaapapapapa/audioos/actions/runs/52928165427)で、[基準版 A](https://github.com/apaapapapapa/audioos/actions/runs/52928165427/job/163864206808)と[新版 B](https://github.com/apaapapapapa/audioos/actions/runs/52928165427/job/163864207131)をそれぞれ別の Ubuntu 24.04 ランナーでビルドした。開発環境では V3-01 の A を保存し、CI の B を適用した。復旧時はそれぞれ最初の A と同一のカーネルとディスクを再選択した。両環境の[起動ログ抜粋と SHA-256](evidence/v3-2026-12-31.txt)を保存した。

表は各回の Host ／ Target の実経過秒数。検査と電源断を含む。QEMU の `virt`、Cortex-A72 × 1、TCG、RAM 1,024 MiB、`console=ttyAMA0 root=/dev/vda rootwait rw panic=1 quiet systemd.show_status=no` を使用した。

| 環境                                                                                                            |     基準版 A |       新版 B |       復旧 A | PCM 一致 |
| --------------------------------------------------------------------------------------------------------------- | -----------: | -----------: | -----------: | -------: |
| [GitHub Actions](https://github.com/apaapapapapa/audioos/actions/runs/52928165427/job/163873810966)・QEMU 8.2.2 | 13.8 ／ 13.7 | 13.9 ／ 13.4 | 13.6 ／ 13.4 |  30 / 30 |
| 開発環境・QEMU 10.0.13                                                                                          | 59.3 ／ 69.1 | 37.2 ／ 55.3 | 38.3 ／ 41.2 |  30 / 30 |

各環境で自動起動 6 / 6、サービス再起動 0 回。常用 24 件と追加の 192 kHz / 32 bit 6 件がすべて一致した。2 環境で計 12 起動、60 件の照合に合格。ハッシュは保存したイメージの同一性を検査したもので、再ビルド間のバイナリ一致は判定していない。[通常の CI](https://github.com/apaapapapapa/audioos/actions/runs/52928165430) も成功した。Pi 5 と D-100 の実機、音質、実機の更新失敗からの自動復旧は未評価。

## V4 LAN

[操作画面の試験](../.github/workflows/v4-browser.yml)と[音声経路の試験](../.github/workflows/v4-network.yml)を GitHub Actions の `Run workflow` から実行できる。長時間のジョブは手動実行と該当する試験コード・ワークフローを変更したときに走る。音声経路の試験は転送処理（`wire.rs`）または再生処理（`playback.rs`）を変更して `main` に反映したときにも走る。[通常の CI](../.github/workflows/ci.yml) では x86-64 と ARM64 の両方で Target の応答を保留する短い回帰試験を実行する。

### 再現手順

Ubuntu 24.04、[開発環境](../README.md#開発環境)の Rust・Node.js・pnpm、[pyproject.toml](../pyproject.toml) で指定した版の [uv](https://docs.astral.sh/uv/getting-started/installation/)、Chrome または Chromium を使う。Linux のネットワーク名前空間、veth、netem と FUSE が必要。使い捨ての試験環境で、`sudo -n` が使える一般ユーザーとして実行する。ループバックの 8787 と 8788 は空けておく。

```sh
sudo apt-get update
sudo apt-get install -y iproute2 libasound2-dev pkg-config sshfs openssh-sftp-server
test -c /dev/fuse || sudo modprobe fuse
uv sync --locked
source .venv/bin/activate
export V4_CHROMIUM="$(command -v google-chrome || command -v chromium)"
bash scripts/v4/build.sh
pnpm install --frozen-lockfile
pnpm build
python3 -B scripts/v4/position.py
bash scripts/v4/lan.sh scripts/v4/controls.py
bash scripts/v4/lan.sh scripts/v4/browser.py
bash scripts/v4/lan.sh scripts/v4/network.py delay
bash scripts/v4/lan.sh scripts/v4/network.py clock
bash scripts/v4/lan.sh scripts/v4/network.py loss
bash scripts/v4/lan.sh scripts/v4/failure.py target
bash scripts/v4/lan.sh scripts/v4/failure.py source
```

- **分離方法**　[lan.sh](../scripts/v4/lan.sh) は Host と Target を同じ Linux 上の別々のネットワーク名前空間に置く。外部へのデフォルト経路を持たない仮想 LAN 上で、配布用の `host-only` から Target へ TCP で送る。遅延と損失を加えるのは Host 側の仮想インターフェース `audio0` の送信方向だけ。試験後に両方の名前空間を削除する。V3 の QEMU イメージは使用しない。
- **照合方法**　[rig.py](../scripts/v4/rig.py) が曲と位置を識別できる 48 kHz / 16 bit ステレオ WAV を生成する。Target の仮想 ALSA から FIFO を介して毎秒 192,000 バイトを目安に読み、全長と全バイトを照合する。PCM の一致と、実時間内に届いた量を別々に記録する。
- **画面の判定**　ビルド済みの PWA をタッチ対応に設定したブラウザで開く。横画面では 600 秒、600 秒、630 秒の 3 曲を使う。画面だけを切断し、別の試験プロセスが約 5 秒ごとに Host の進行を確認する。復帰時に曲 ID・再生状態の一致、操作の再送 0 回を確認する。位置は秒単位の画面表示に合わせ、画面の進捗値・Host・取得済み PCM の最大差を今回の判定では 1,000 ms 以内とした。3 曲目の PCM 位置は累計から最初の 1,200 秒を引いて求める。
- **共有切断**　試験用の読み取り専用 SFTP を SSHFS の `directport` と `direct_io` でマウントし、WAV を開いた後にサーバーを止める。この接続は隔離した試験専用。無応答が続くネットワークマウントや実機 NAS の動作は別途確認する。

短時間の動作確認には `python3 -B scripts/v4/controls.py`、`python3 -B scripts/v4/browser.py --smoke`、`python3 -B scripts/v4/failure.py target --smoke` を使える。ループバックでの結果は仮想 LAN の合格件数に含めない。

### V4 の試験記録　2026 年 12 月 31 日

**V4-01／予備試験**　[初回の通信試験](https://github.com/apaapapapapa/audioos/actions/runs/52932998012)では、片方向 20 ms の遅延を加えた 300.001 秒間に、297.856 秒分の PCM を取得した。別の試験で、20 ms 分の受領応答を 5 回返し、6 回目を約 1.35 秒保留した。確認済みの位置は 100 ms だが、新しい SSE 接続は 1,353 ms、状態 API は 1,355 ms を返した。

**修正**　[Host の再生位置を変更](https://github.com/apaapapapapa/audioos/commit/f40e9890f6893661f0ed9c345034198e59bdef99)し、WAV の読み出しや Target の応答を待つ時間を加算しないようにした。再生中のストリームごとに、出力先が受け付けたフレーム数から経過時間を求める。[通常の CI](https://github.com/apaapapapapa/audioos/actions/runs/52934285676) では両アーキテクチャで、応答を保留中は 100 ms、応答後は 120 ms となり、状態 API と新規 SSE が一致した。[v1.0.1](https://github.com/apaapapapapa/audioos/releases/tag/v1.0.1) にこの修正を含む。

#### 音声経路　V4-02

[修正後の 4 条件](https://github.com/apaapapapapa/audioos/actions/runs/52933402199)はすべて合格。遅延と損失はそれぞれ 310 秒の音源の再生中に 5 分間加えた。表の送出・破棄は `tc` のカウンター差分。1% は損失の設定値で、破棄件数は実測値。

| 条件                                                                                                   |   適用時間 |   送出 | 破棄 | 期間内の取得量 | 期間終了時の Host と PCM の差 |                     完了時の一致 |
| ------------------------------------------------------------------------------------------------------ | ---------: | -----: | ---: | -------------: | ----------------------------: | -------------------------------: |
| [片方向 20 ms 遅延](https://github.com/apaapapapapa/audioos/actions/runs/52933402199/job/163881504199) | 300.001 秒 | 59,577 |    0 |   298.173 秒分 |                         80 ms | 14,880,000 / 14,880,000 フレーム |
| [1% 損失](https://github.com/apaapapapapa/audioos/actions/runs/52933402199/job/163881503991)           | 300.001 秒 | 60,007 |  410 |   300.001 秒分 |                        380 ms | 14,880,000 / 14,880,000 フレーム |

**V4-02 で見つかった課題**　両条件で、負荷を外して最後まで受信すると 59,520,000 バイトが一致し、欠落・重複は各 0。遅延を加えた間は実時間に対して約 1.83 秒分の遅れが生じた。[v1.0.1 の転送方式](https://github.com/apaapapapapa/audioos/blob/v1.0.1/audio-output/src/wire.rs)は 48 kHz で 20 ms 相当の 1 ブロックごとに応答を待っていた。片方向だけで 20 ms かかる経路では処理時間の余裕がなく、V4-04 で転送方法を見直した。

| 障害                                                                                                | 停止までに取得した正しい先頭部分 | 切断処理の開始から失敗通知の受信まで | 復旧後の自動再生 | 再指示後                   |
| --------------------------------------------------------------------------------------------------- | -------------------------------: | -----------------------------------: | ---------------: | -------------------------- |
| [Target 停止](https://github.com/apaapapapapa/audioos/actions/runs/52933402199/job/163881504364)    |                  63,360 フレーム |                                 3 ms |             0 回 | 1 回、384,000 フレーム一致 |
| [音源共有の切断](https://github.com/apaapapapapa/audioos/actions/runs/52933402199/job/163881503741) |                  68,160 フレーム |                                14 ms |             0 回 | 1 回、384,000 フレーム一致 |

いずれも Host が動作したまま SSE と状態 API で `failed=true`、`playing=false` を確認した。復旧後に 2 秒間待ち、先頭からの再生を 1 回指示すると 8 秒分の全バイトが一致した。通知時間は切断処理を含む各 1 回の観測値。

#### 操作画面　V4-01〜03

Ubuntu 24.04 の Chrome 158.0.8127.88 と Playwright 1.62.0 を使用。横画面（1,024 × 768）で操作画面だけを切断した。表は接続を戻した時点の 3 曲目の位置。V4-01 は修正前の参考値。通常の通信だけでは応答待ちの不具合を検出できなかった。

| 試験                                                                      |     切断時間 |       画面 |       Host | 取得済み PCM | 最大差 |
| ------------------------------------------------------------------------- | -----------: | ---------: | ---------: | -----------: | -----: |
| [V4-01](https://github.com/apaapapapapa/audioos/actions/runs/52932627929) | 1,800.004 秒 | 600,484 ms | 600,525 ms |   600,192 ms | 333 ms |
| [V4-02](https://github.com/apaapapapapa/audioos/actions/runs/52933402197) | 1,800.006 秒 | 600,580 ms | 600,620 ms |   600,234 ms | 386 ms |
| [V4-03](https://github.com/apaapapapapa/audioos/actions/runs/52934544602) | 1,800.009 秒 | 600,600 ms | 600,620 ms |   600,226 ms | 394 ms |

**V4-03／画面の最終判定　合格。** [試験用の画面配信を毎回起動し直し](https://github.com/apaapapapapa/audioos/commit/7bf8cefe6a81fbb85cdc8f6436f081fc5b856f58)、縦画面（768 × 1,024）で選曲、一時停止・再開、曲送り・戻し、同期休止・再接続、Target 停止の表示、手動再開と停止を確認した。横画面では切断中も検索ができ、再生操作は無効になった。再生は 1 曲目 → 2 曲目 → 3 曲目と進み、復帰時の曲 ID・再生状態が一致。画面と Host の差は 20 ms、3 者の最大差は 394 ms、指示の再送は 0 回だった。3 曲計 1,830 秒の 87,840,000 フレーム（351,360,000 バイト）が一致した。

**回帰試験と限界**　V4-02 と V4-03 で製品コードは同一。[Web・Rust の CI](https://github.com/apaapapapapa/audioos/actions/runs/52934544578) が成功した。開発環境の QEMU 10.0.13 でも V2 は起動 3 / 3 と仮想 USB の再接続、V3 は 6 起動、サービス再起動 0 回、PCM 30 / 30 件の一致を確認した。V3 は既存の Buildroot カーネルとルートファイルシステムを流用し、保存済みの旧版 → 修正版を組み込んだ新版 → 保存済みの旧版で試した。[試験ログ抜粋とイメージ識別情報](evidence/v4-2026-12-31.txt)を参照。iPad 実機のスリープ・復帰は P2 で扱う。次は V5 の単体構成での 8 時間運転と負荷測定。

### V4-04・V4-05　片方向 20 ms の遅延を再試験

**5 分間で約 1.83 秒分遅れる現象は、修正後の仮想 LAN で再現しなかった。** [v1.0.2](https://github.com/apaapapapapa/audioos/releases/tag/v1.0.2) の Host は、前のブロックへの応答を待つ間に次の 1 ブロックを送る。[送信上限は未確認 2 ブロック](https://github.com/apaapapapapa/audioos/blob/fd6225a7546971add6ec976d25de2b846c68c445/audio-output/src/wire.rs)。受け取った順に応答する Target と AOS1 のデータ形式は変えていない。

#### 同じ負荷での比較

Ubuntu 24.04 の x86-64 上で、48 kHz / 16 bit のステレオ音源を Host から Target に送った。仮想 ALSA と従来の FIFO 読み出しを使い、再生中に Host の送信方向だけに遅延を加えた。差は経過時間から期間中に読み出した PCM の長さを引いた値。負の値は読み出しが先行したことを示す。

| 条件                                                                                                        |   実経過秒 | 取得した音声の秒数 |  終了時の差 | 約 5 秒ごとの最大絶対差 |
| ----------------------------------------------------------------------------------------------------------- | ---------: | -----------------: | ----------: | ----------------------: |
| [V4-02 旧版・20 ms 遅延](https://github.com/apaapapapapa/audioos/actions/runs/52933402199/job/163881504199) |    300.001 |            298.173 | 約 1,828 ms |                  未測定 |
| [V4-04・20 ms 遅延](https://github.com/apaapapapapa/audioos/actions/runs/52943769566/job/163916185281)      | 300.000075 |         299.989333 |   10.742 ms |               13.849 ms |
| [V4-05・20 ms 遅延](https://github.com/apaapapapapa/audioos/actions/runs/52944833395/job/163919716349)      | 300.000103 |         299.989333 |   10.769 ms |               18.247 ms |
| [V4-04・1% 損失](https://github.com/apaapapapapa/audioos/actions/runs/52943769566/job/163916185257)         | 300.000108 |         299.989333 |   10.775 ms |               15.630 ms |
| [V4-05・1% 損失](https://github.com/apaapapapapa/audioos/actions/runs/52944833395/job/163919716274)         | 300.000092 |         300.010667 |  -10.575 ms |               14.716 ms |

新しい試験は各時点の絶対差を **40 ms 以内**とした。1 回の読み出しが最大 4,096 バイト（約 21.33 ms）なので、読み取りの粒度と実行タイミングの揺れを考慮し、音声 2 ブロック分を上限にした。旧版は期間終了後の統計取得を挟んで PCM の量を読んでいた。今回は時刻と量を続けて記録した。約 11 ms の差は 1 回の読み出し幅より小さく、一定の遅れが毎回蓄積するという意味ではない。

#### 10 ms ごとに必要な音声があるか

同じ遅延を加え、別の試験で FIFO を 16 KiB に制限した。実データが 40 ms 分以上たまってから読み出しを始め、通常再生中に遅延を加えた。10 ms ごとの予定時刻に 480 フレーム（1,920 バイト）を要求し、直前の残量と読み出し処理の遅れを記録した。無音の挿入や予定時刻のリセットは行わない。

| 試験                                                                                              | 5 分間の供給不足 | 読み出し前の最小残量 | 読み出し処理の最大遅れ | 約 5 秒ごとの最大絶対差 |
| ------------------------------------------------------------------------------------------------- | ---------------: | -------------------: | ---------------------: | ----------------------: |
| [V4-04 x86-64](https://github.com/apaapapapapa/audioos/actions/runs/52943769566/job/163916185477) |    0 / 30,000 回 |                70 ms |               0.574 ms |                8.379 ms |
| [V4-05 x86-64](https://github.com/apaapapapapa/audioos/actions/runs/52944833395/job/163919716426) |    0 / 30,000 回 |                60 ms |              30.893 ms |               26.258 ms |
| [V4-05 ARM64](https://github.com/apaapapapapa/audioos/actions/runs/52944833395/job/163919716275)  |    0 / 30,000 回 |                70 ms |               1.825 ms |                8.441 ms |

3 回とも 300 秒分を取得し、全 90,000 回で必要量を確保した。従来の読み出しを含め、遅延 5 回・損失 2 回の全 7 回で、負荷を外して最後まで受信した 310 秒分（各 14,880,000 フレーム）の全バイトが一致した。

**適用範囲**　この残量は試験用 FIFO の測定値。開発環境で Python の TCP 中継処理に 20 ms の待ち時間を設けた補助試験では、修正版でも 20 秒間に 53 回、再試験で 5 回の供給不足を観測した。読み出し処理自体の最大遅れはそれぞれ約 68 ms と 76 ms。中継処理を含めた実際の片道遅延は固定できず、今回の仮想 LAN とは条件が異なる。長い処理停止への耐性や実際の USB DAC での音切れは未評価。

#### 再生位置と復旧の回帰試験

[通常の CI](https://github.com/apaapapapapa/audioos/actions/runs/52943769577) で x86-64 と ARM64 の双方を検証した。100 ms 分を確認後に応答を 1.35 秒保留しても、未確認の 3 ブロック目は送らず、状態 API と再接続時の通知はともに 100 ms を維持した。次の応答で 120 ms に進んだ。曲末の 1 ms 分が拒否されると 20 ms で、最後の PCM が受理されて出力完了だけが拒否されると 21 ms で停止し、どちらも失敗を通知した。

- [操作画面](https://github.com/apaapapapapa/audioos/actions/runs/52943769536)　1,800.007 秒の切断後、3 曲目の画面と Host の差は 20 ms。取得済み PCM を含めた最大差は 394 ms。指示の再送は 0 回。3 曲の 87,840,000 フレームが一致した。
- [音声経路の初回](https://github.com/apaapapapapa/audioos/actions/runs/52943769566)と[再試験](https://github.com/apaapapapapa/audioos/actions/runs/52944833395)　Target 停止と音源共有の切断で失敗を通知し、復旧後の自動再生は 0 回。再指示 1 回でそれぞれ 384,000 フレームが一致した。両回で製品コードは同一。
- ARM64　開発環境では V2 の 3 起動で仮想 USB の取り外しと再接続に合格。V3 は同じ Buildroot 基盤で v1.0.1 → v1.0.2 → 保存した v1.0.1 を確認した。予備の 2 回でログイン表示が検査結果と同じ行に出たため、[既知の表示だけを取り除くよう修正](https://github.com/apaapapapapa/audioos/commit/4246804e1de8cbd87d663fe3029e38c8624dc98f)した。再実行と[GitHub で新規ビルドした 2 版の復旧試験](https://github.com/apaapapapapa/audioos/actions/runs/52944833368)は、各 6 起動で PCM 30 / 30 件が一致した。

[測定ログ抜粋・コミット・イメージの識別情報](evidence/v4-lan-2026-12-31.txt)に各試験の条件と結果を収録した。

## V5 standalone

**1 月 2 日の手元試験**　[Ubuntu のセットアップ](ubuntu.md)を確認し、リポジトリ直下で `bash scripts/ubuntu.sh test`、`python3 scripts/v5-v7/start.py boot`、`python3 scripts/v5-v7/start.py day` を順に実行する。[試験一式](../scripts/v5-v7/)には配布時の V5 と V7 を収録した。V5 標準条件は 80 ms、CPU 固定なし。実行後は `scripts/v5-v7/results/` の ZIP を保存する。

**1 月 1 日時点の経過**　x86-64 と ARM64 の切替試験に合格。CPU 配置と ALSA の出力バッファ長を比較した。最初の 2 回はバッファ枯渇で不合格。再試験は開発環境への接続が切れ、240 曲を通して再生した記録が残らなかった。P0 の実機試験と Pi 5 の発注は保留。

[試験用実装 1484ef7](https://github.com/apaapapapapa/audioos/commit/1484ef75f5aa94dacc7d19249ceff5b1a23e410e) ／ [Web と Rust の CI](https://github.com/apaapapapapa/audioos/actions/runs/52967580870) ／ [V5 のジョブ](https://github.com/apaapapapapa/audioos/actions/runs/52967580934) ／ [実測値と枯渇ログ](evidence/v5-2026-12-31.txt)

[単体 Host v1.1.0](https://github.com/apaapapapapa/audioos/releases/tag/v1.1.0) ／ [V5-07〜09 の測定](https://github.com/apaapapapapa/audioos/actions/runs/52971588514) ／ [各試行の実測値と中断時の記録](evidence/v5-2027-01-01.txt)

### V5-01・03・04　同形式の再オープンとレート切替

各行は独立した 151 曲の試行。再オープン 100 回、レート切替 50 回を完了し、各 14,055,900 フレームの照合で不一致と予期しない停止は各 0。バッファの枯渇は別に判定した。処理時間は各 7,399 標本。

| 試行・環境                                                                                      | 経過（秒） | 枯渇 | 残量最小（ms） |    CPU | 最大 RSS（KiB） | 処理 p99.9（ms） | 処理最大（ms） |
| ----------------------------------------------------------------------------------------------- | ---------: | ---: | -------------: | -----: | --------------: | ---------------: | -------------: |
| 01・開発 VM                                                                                     |    151.233 |    3 |          0.000 | 0.628% |           2,920 |            1.665 |          5.115 |
| [03・x86-64](https://github.com/apaapapapapa/audioos/actions/runs/52967580934/job/163995370047) |    151.083 |    0 |         59.324 | 0.152% |           4,696 |            0.071 |          0.231 |
| [03・ARM64](https://github.com/apaapapapapa/audioos/actions/runs/52967580934/job/163995370451)  |    151.092 |    0 |         52.673 | 0.192% |           3,888 |            0.055 |          0.058 |
| 04・開発 VM＋監視                                                                               |    151.267 |    4 |          0.000 | 0.615% |           2,844 |            1.335 |         42.126 |

V5-01 は枯渇時の詳細ログを追加する前の開発環境。4 形式を各 1 秒流した予備試験でも枯渇が 1 回あった。V5-03 は GitHub Actions の Ubuntu 24.04。V5-04 は V5-01 の開発環境で独立した監視プロセスを追加した補助試験。別プロセスで 20 ms の待機を繰り返し、単調時計で観測した間隔が 35 ms 以上のものを抽出した。枯渇 4 回すべてに 73.40〜100.07 ms の観測間隔が重なった。うち 3 回は仮想マシン全体の CPU steal カウンターも増加。複数プロセスに共通する遅延が示唆されるが、原因は確定していない。

### V5-02　8 時間試験の初回（不合格）

4 形式を各 1 秒流す予備試験で 380,100 フレームが一致し、枯渇は 0 回。続く耐久試験では最初の 44.1 kHz / 16 bit の 120 秒分（5,292,000 フレーム）を照合後、開始から 120.892 秒で試験を打ち切った。240 曲のうち完了したのは 1 曲。残り 239 曲と 8 時間通算の CPU・RSS は未評価。

6 回とも仮想出力の空き待ち中にバッファが空になった。該当ブロックの準備は 0.029〜0.180 ms、待機は 86.36〜101.18 ms、枯渇の最長は 21.76 ms。1 曲分の処理時間は p99.9 が 3.871 ms、最大 37.633 ms。実機 USB の音切れの有無は判断できない。

### V5-06・07　出力バッファの選択と再試験

**V5-06**　最初の開発環境で標準の 80 ms のまま再試験。1 曲目の 5,292,000 フレームが一致したが、仮想出力の空き待ち中に 4 回枯渇した。最長 22.08 ms。初回と同じく不合格とした。

**V5-07**　[単体 Host に 500 ms の選択肢を追加](https://github.com/apaapapapapa/audioos/commit/b520f74496f0f9d69609ea1fe5b765433e4a42a0)した。既定の 80 ms と同じく、WAV を約 20 ms ずつ読み出す。V5 の仮想出力は両方の長さを提示し、Host が選択した実際の長さを曲ごとに確認する。250 ms 停止させると 80 ms は枯渇し、500 ms は再生を維持。670 ms 停止させると 500 ms でも枯渇を検出した。

Ubuntu 24.04 の x86-64・ARM64 で 80 ms と 500 ms を各 1 回、計 4 条件で実行。各条件で再オープン 100 回、レート切替 50 回が成功し、14,055,900 フレームが一致した。枯渇・予期しない停止は各 0 回。最小残量は 80 ms で順に 59.02／54.74 ms、500 ms で 479.51／477.42 ms だった。

### V5-05・08・09　負荷の比較

3 つの比較では、各ジョブ内で同じ x86-64 ランナーを使い、1 回 30 分で 3 組ずつ測定した。全 18 回で各 60 曲、171,045,000 フレームが一致し、枯渇と予期しない停止は各 0 回。以下の平均は各条件 3 回の算術平均。ジョブ間の差は比較しない。

**[V5-05　80 ms での CPU 配置](https://github.com/apaapapapapa/audioos/actions/runs/52967580934/job/163995370392)**　v1.0.2 では、再生スレッドを固定すると平均 CPU 使用率が 0.12278% から 0.10981% に下がった。一方、3 組中 2 組で処理時間の p99.9 と最大値が増え、全組でバッファの最小残量が減った。

**[V5-08　500 ms での CPU 配置](https://github.com/apaapapapapa/audioos/actions/runs/52971588514/job/164008640172)**　v1.1.0 でも固定で平均 CPU 使用率が 0.21407% から 0.19907% に下がった。処理時間の最大値は 3 組中 2 組で増え、最小残量は全組で減った。CPU 配置は引き続き OS に任せる。

**[V5-09　出力バッファ長](https://github.com/apaapapapapa/audioos/actions/runs/52971588514/job/164008640210)**　v1.1.0 で CPU を固定せず、80 ms と 500 ms を比較。最小残量の平均は 58.53 ms から 478.69 ms に増えた。平均 CPU 使用率は順に 0.20185% と 0.19814%。500 ms では全組で処理時間の p99.9 と最大 RSS が増えた。各試行の p99.9 の平均は 42.98 µs と 48.62 µs、最大 RSS の平均は 4,567 KiB と 4,633 KiB だった。

**採用する設定**　標準は 80 ms を維持する。500 ms はスケジューリングの遅れに備えて残量を増やしたい場合の選択肢とする。一時停止後も書き込み済みの音声が最大約 0.5 秒流れる場合がある。実機の音質は評価していない。

### V5-10〜13　8 時間試験の中断

開発環境が切断され、再接続先に同じ Host と全区間の記録が残らなかった。以下は最後に照合できた区間。各回の終了時刻や未観測の区間の成否、8 時間通算の CPU・RSS・処理時間は未評価。別々の試行を合算しない。

- **V5-10・11**　500 ms と、再構築後の 80 ms でそれぞれ 4 曲、8 分、45,612,000 フレームまで一致。枯渇は各 0 回、最小残量は順に 349.57／56.09 ms。V5-11 では事前に 151 曲の切替試験にも合格した。
- **V5-12・13**　配布用の試験一式を使い、500 ms で別々に開始。V5-12 は 4 曲、8 分、45,612,000 フレーム、V5-13 は 6 曲、12 分、56,664,000 フレームまで一致。枯渇は各 0 回、最小残量は順に 445.72／342.87 ms。

### V5-14　1 月 2 日の標準条件での再試験

**合格。** 手元の Linux 7.3.0-27-generic、x86-64、単体 Host、仮想 ALSA、CPU 固定なし、80 ms、独立タイマー有効。[V5 キット](https://github.com/apaapapapapa/audioos/actions/runs/52987918683)（`077424b30359`）を使う次の 2 試行が標準コース `day` でともに成功した。仮想化は未検出。実機 USB は使っていない。

- **切替**　151 曲、同形式の再オープン 100 回、レート変更 50 回、14,055,900 フレーム。最小残量 59.168 ms。
- **耐久**　同じ Host で 240 曲、レート変更 239 回、2,736,720,000 フレーム。単調時計 28,800.394345 秒、壁時計 28,800.394354 秒。処理時間 1,439,760 件、p99.9 は 79.693 µs、最大 252.560 µs。CPU 0.57534%、最大 RSS 5,080 KiB、最小残量 58.374 ms。両試行とも PCM 不一致・枯渇・意図しない停止・記録欠落は各 0。
- **要調査**　`events.txt` の次曲の消費開始から前曲の消費終了を引いた 239 境界の中央値は 0.458 ms。1 ms を超えたのは 45、113、182、212 曲目の直後で、順に 42.450、40.867、42.553、27.759 ms。独立タイマーの最大遅れ 22.745 ms は別プロセスの値。どちらからも DAC の無音時間や原因を特定できない。

### V5 の再現手順

**ビルド済みの試験一式を使う場合**　[Linux 向けの試験一式](https://github.com/apaapapapapa/audioos/actions/runs/52987918683)の Artifacts から CPU に合う ZIP を取得し、展開先で `python3 run-v5.py` を実行する。終了後に生成される `v5-endurance-*.zip` にビルド情報と試験結果が入る。試験一式の保存期限後は [V5 Linux endurance kit](../.github/workflows/v5-kit.yml) を手動実行して再作成できる。[実行条件と記録内容](../scripts/v5-kit/README.md)を参照。

**ソースから実行する場合**　Linux で V1 と同じビルド環境を用意し、TCP 8787 を空ける。常用 4 形式のステレオ WAV はフレーム番号と曲 ID を符号化した試験信号。実機には出力しない。試験ごとに `target/v5/` の下に新しい記録先を作る。実行中はスリープさせず、同じマシンで他の試験やビルドを同時に走らせない。

```sh
bash scripts/v5/build.sh
python3 -B scripts/v5/test_run.py
python3 -B scripts/v5/run.py smoke
python3 -B scripts/v5/run.py switch
python3 -B scripts/v5/run.py compare
python3 -B scripts/v5/run.py compare --buffer-ms 500
python3 -B scripts/v5/run.py compare-buffer
python3 -B scripts/v5/run.py endurance --stop-on-underrun
```

- **試験対象**　[配布用 Host](../scripts/v5/build.sh) を単体モードで起動し、子プロセスだけに[試験用 ALSA 出力](../scripts/v5/clock.c)を指定する。1 試行につき再生キューの登録は 1 回。製品の設定、アーカイブ、実機の音声経路は変更しない。
- **再生速度**　20 ms 分ずつ全フレームを照合し、実際の出力バッファ長（80 ms または 500 ms）に相当するフレームがそろった時点から単調時計に合わせて消費する。次の 20 ms 分の空きができるまで書き込みを待たせる。書き込む直前の残量が 0 以下なら枯渇とし、失った時間は早送りで取り戻さない。曲末は最後のフレームの消費まで待つ。曲間は別に計測し、連続波形の確認は P2 で行う。
- **短時間試験**　`smoke` は 4 形式を各 1 秒。`switch` は 1 秒の 151 曲を並べる。同じ形式で内容の異なる 2 種類を交互に 3 曲再生し、次のレートへ移る操作を 50 組繰り返す。最後の切替先を含め、同形式の再オープン 100 回とレート切替 50 回を区別する。
- **配置比較**　`compare` は同じマシンで、A（標準）と B（再生スレッドだけを使用可能な最小番号の論理 CPU に固定）を AB・BA・AB 順に各 30 分、計 3 時間測定する。各試行は各形式 30 秒を 15 周。先読み量とバッファは固定。全試行の安定性と 3 組の処理時間・CPU・メモリ・最小残量を照合し、改善が再現しない設定は採用しない。`compare-buffer` は CPU 固定なしで A を 80 ms、B を 500 ms とし、同じ順序と負荷で比べる。
- **耐久**　`endurance` は 44.1 / 16、48 / 16、96 / 24、192 / 24（kHz / bit）を各 120 秒、同じ Host で 60 周。合計 240 曲、28,800 秒、2,736,720,000 フレーム。分割結果や短縮版を合算しない。`--stop-on-underrun` 付きでは枯渇した曲の記録を保存して不合格で終了する。原因調査のため枯渇後も全曲を流す場合はこの引数を外す。判定基準は同じ。

### V5 の判定と記録

[測定プログラム](../scripts/v5/run.py)はキュー登録直前から最終停止確認まで、壁時計と単調時計の両方で測る。両時計とも音源長以上、監視のタイムアウトは音源長＋30 秒。区間ごとに形式、曲順、フレーム数、全バイト、消費時間、処理時間の件数を照合する。PCM 不一致、停止、枯渇、記録欠落は失敗。試験器自体の[回帰試験](../scripts/v5/test_run.py)では、最終フレームの 1 バイト破損と出力バッファ長を超えるプロセス停止を検出できることを確認する。

- `result.json` は試行単位、`summary.json` は全試行完了時の集計。`progress.json` は途中経過。CPU は Host 全スレッドのユーザー時間とシステム時間の和を経過時間で割り、1 コアを 100% とする。RSS は開始・終了・ピークを KiB で記録。仮想出力と照合処理の負荷を含み、監視用 Python の負荷は含まない。
- `events.txt` は曲ごとに順番、曲 ID、Hz、bit、フレーム数、消費開始・終了時刻、最小残量、枯渇回数、最大超過時間、処理時間の標本数、実際のバッファ長を記録する。バッファ長は ms、他の時間は ns。`host.log` の枯渇行には、転送開始前・照合中・仮想出力待ちのどの段階で空になったかが残る。
- `times.bin` は前の転送処理を抜ける直前から次の転送処理に入るまでの時間。曲頭を除き、20 ms 分を準備する処理とスケジューリングの遅れを含み、仮想出力の待ちと照合を除く。ネイティブの符号なし 64 bit 整数（ns）で記録し、昇順で件数 × 0.999 を切り上げた順位と最大値を使う。
- [GitHub Actions](../.github/workflows/v5.yml) は x86-64 と ARM64 で `switch`、x86-64 で `compare` と `compare-buffer` を実行する。比較ごとに 6 試行を同じランナーで行う。記録を 30 日間保存。8 時間試験は[標準ランナーの 1 ジョブの時間制限](https://docs.github.com/en/actions/reference/limits)を超えるので、連続稼働できる Linux で個別に実行する。

## V6 memory

**2027 年 1 月 1 日・3 方式の切替と PCM 照合に合格。** [v1.2.0](https://github.com/apaapapapapa/audioos/releases/tag/v1.2.0) で Host に 1 曲とアルバムの先読みを追加した。既定は逐次再生、単体の出力バッファは標準 80 ms。V5 の 8 時間試験は [v1.1.0 の試験一式](https://github.com/apaapapapapa/audioos/actions/runs/52987918683) で判定する。V6 の短時間の結果は加算しない。

### V6-01　再生方式と容量制限

停止中に Web の「再生方式」で選ぶ。[起動設定と API](../README.md)も用意した。Host が WAV の PCM 部分を保持し、出力先を開く前に対象の読み込みを終える。単体では ALSA に、分離構成では従来の AOS1 で Target に、同じ形式のまま渡す。Target への通信は続く。

- **逐次再生**　約 20 ms ずつ読む。先読み用 PCM の保持量は 0。
- **1 曲を RAM に**　曲ごとに全フレームを確保する。次曲の読み込みが遅いと曲間が延びる。
- **アルバムを RAM に**　キュー全体を 1 アルバムとして先に読み、途中の曲から始める場合も全曲を保持する。同じ ID の繰り返しは 1 曲分で済む。

既定の PCM 上限は 1,024 MiB。キュー登録前に 1 曲ごとの容量または異なる ID の合計を検査する。上限を超えると HTTP 413 で拒否し、元のキューを維持する。先読み中は 256 KiB ごとに停止指示を確認する。OS がファイルを開く処理や読み出しで待機している間は、その処理が戻ってから停止する。一時停止中は保持し、停止・終端・失敗時に解放する。OS のページ固定は行わない。

### V6-02　配布物と操作画面

[配布物の試験](https://github.com/apaapapapapa/audioos/actions/runs/53087581662)で Ubuntu 24.04 の x86-64 と ARM64 を検査。各 CPU で単体・標準 Host と Target・Host 専用版と Target の 3 構成、再生 3 方式、常用 4 形式と 192 kHz／32 bit の計 45 条件。各条件で通常再生と一時停止・再開を 1 回ずつ実施し、各 32,771 フレームが一致した。合計 180 回のうち 120 回がメモリ再生。そのうち一時停止・再開の 60 回では、一時停止中に元の WAV を 0 バイトにしても再開後の PCM が一致した。

アルバムの末尾の音源を削除した場合、アルバム方式では出力前に停止し、曲単位では直前の曲を再生してから停止した。上限 1 MiB でちょうど収まる曲と 4 バイト超える曲、重複 ID、キュー途中からの開始を検証。単体試験で先読みの途中に停止し、出力を開かずに読み込み済みの PCM を解放することも確認した。

[タッチ操作と実時間の試験](https://github.com/apaapapapapa/audioos/actions/runs/53087794861)では、Chromium で 3 方式を選び、再生中と一時停止中に切替が無効になること、停止後の切替、画面の再接続を確認した。アルバムの先読み後に全音源を削除し、画面を再読込して前の曲に戻れた。iPad 実機での操作や実際の NAS の障害復旧は別に検証する。

### V6-03　実時間の仮想出力

[試験コード](https://github.com/apaapapapapa/audioos/commit/f9e72fdd7dac2b2c046e51920210f5af3330f538)は V5 の仮想 ALSA を使い、1 曲とアルバムの両方式で 80 ms・500 ms の各設定を検査する。常用 4 形式で異なる PCM の 8 音源を用意し、先頭の音源を最後にもう一度再生する。アルバムは出力開始後に全音源を空にし、曲単位では各 ID の最後の再生が始まった時点でその音源を空にする。

各条件で 1 秒の 9 曲を再生し、同形式の再オープン 4 回、レート変更 4 回、804,300 フレーム、処理時間 441 件を確認した。開発用 Linux と GitHub の両 CPU で PCM 不一致、予期しない停止、枯渇は各 0 回。[各試行の実時間と最小残量](evidence/v6-2027-01-01.txt)を参照。

再現には Linux で TCP 8787 と 8788 を空け、次を順に実行する。タッチ操作の試験は [V6 のワークフロー](../.github/workflows/v6.yml) に従い、別途 Playwright と Chromium を用意する。

```sh
bash scripts/check-packages.sh
bash scripts/v5/build.sh
python3 -B scripts/v6/timed.py
```

### V6-04　60 分相当のアルバムの保持と解放

[容量試験](../scripts/v6/capacity.py)は 48 kHz／16 bit ステレオの 5 分相当の WAV を 12 曲用意する。各曲の先頭に識別用のデータを置き、残りを無音にしたスパースファイルを使う。開発用 Linux x86-64 で Host 専用版が 691,200,000 バイトの PCM を保持した。再生中に 4,147,200,000 バイトの別キューを指定すると HTTP 413 が返り、元のキューの 7 曲目がそのまま再生を続けた。元ファイルを削除して 7 曲目で一時停止し、12 曲目に移った時点の PCM を照合した。

Host の RSS は開始前 2,196 KiB、保持中 677,248 KiB、停止後 2,224 KiB。これは 1 回の観測値。全曲を RAM に格納する容量と一部の再生を検証した。60 分連続での出力や実ストレージの読み込み速度は未評価。空きメモリ 1 GiB 以上の Linux で次の順に再現する。

```sh
bash scripts/v4/build.sh
python3 -B scripts/v6/capacity.py
```

### V6-05　1 月 2 日のメモリ再生の回帰試験

[手元試験の構成](../scripts/v5-v7/README.md)に従い、[V7 キット](https://github.com/apaapapapapa/audioos/actions/runs/53092692724)（`fa7c50a935c9`）の Host で V6 の機能を検査した。容量超過の 1 試行だけ V5 仮想出力を使用。HTTP 413 後も 352,800 バイトを保持し、再生終了後は 0。残りは V7 仮想出力で 1 曲・アルバムと 80・500 ms を組み合わせ、各 9 曲を照合した。全 5 試行、延べ 37 曲に合格した。

### V6-06　アルバム交換とギャップレス再生

[開発優先度 P0 の試験](playback-plan.md)を [x86-64](https://github.com/apaapapapapa/audioos/actions/runs/53227951521/job/164833954953) と [ARM64](https://github.com/apaapapapapa/audioos/actions/runs/53227951521/job/164833954761) で実行した。どちらも同一 Host で 100 回の交換後、毎回停止すると保持 PCM は 0 バイト、ファイル記述子は開始時と同じ 7 個だった。解放後の RSS（初回／最小／最大／最終、KiB）は x86-64 で 5,320／4,696／5,344／4,700、ARM64 で 4,512／3,880／4,536／3,892。上限超過時の元キュー保持、先読み中の停止、一時停止・再開、読込失敗、Target の曲末応答拒否も確認した。

単体とループバックの Host 専用＋Target で、`AUDIOOS_GAPLESS=1` のアルバム RAM を確認した。48 kHz／16 bit の連続カウンターを単一ファイルと 101 分割で再生し、いずれも 96,000 フレームが一致。全 100 境界で出力を維持し、枯渇は 0 回だった。別に測った 48 → 44.1 kHz の再オープン時間（単体／Host 専用）は x86-64 で 0.129／0.271 ms、ARM64 で 0.165／0.465 ms。各 1 回の仮想出力での値で、USB 実機の再ロック時間、音質、V7 の耐久性は別途評価する。

## V7 comparison

**V7 は逐次再生、1 曲、アルバムの 3 方式を単体 Host で比較する。** [V7 の計測器](https://github.com/apaapapapapa/audioos/commit/fa7c50a935c9bfc56ac2ef873812265c1e7a7ea7) は [V6 のリリース版](https://github.com/apaapapapapa/audioos/releases/tag/v1.2.0) と同じ製品コードを使用。V5 の試験一式は変更していない。CPU 固定なし、ALSA 周期 10 ms、出力バッファ 80 ms、20 ms ごとの PCM 供給で統一した。再生方式だけを変える。

### V7-01　測定の再現性

[試験一式の使い方](../scripts/v7/README.md) ／ [両 CPU の予備比較と本比較](https://github.com/apaapapapapa/audioos/actions/runs/53092692724) ／ [自動試験](../scripts/v7/test_v7.py)

V5 と同じ時計付き仮想 ALSA で、44.1 kHz / 16 bit、48 kHz / 16 bit、96 kHz / 24 bit、192 kHz / 24 bit のステレオ整数 PCM を順に流す。120 秒の耐久試験用音源も含めてローカルで生成する。試行ごとに全ファイルを読み、ハッシュを照合して OS のページキャッシュを温める。再生キューは同じ 4 曲の ID を繰り返す。アルバム方式で保持するのは重複を除いた 4 曲分。全曲が異なるアルバムや NAS は別条件となる。

- **区間の境界**　初回のキュー登録直前または前曲の出力完了から、次の仮想出力を開く直前までを準備とする。先読みのほか、ファイルやデバイスの切替を含む。出力を開いてから全フレームの消費を終え、照合記録を書き終えるまでを再生とする。曲頭の初期充填も再生に含める。
- **計測の影響**　[仮想出力側](../scripts/v7/meter.c)で区間終了の単調時計とプロセス CPU 時間を採取し、外部の計測器がカウンターを読む。受信・計測待ちを `observer_ns` に記録し、区間の経過時間と CPU 時間から除く。通算の壁時計と単調時計、曲間時間には待ちを含む。PCM の供給中には計測待ちを入れない。曲ごとに 1 回、状態と保持 PCM 量を照合する。
- **CPU とメモリ**　CPU は Host 全スレッドの CPU 時間を同じ区間の経過時間で割り、1 コアを 100% とする。仮想出力と PCM 照合を含む。準備は短いため CPU 時間も比較する。RSS は開始・各境界・停止時とプロセスの最大値、PCM は再生中の保持量を記録する。
- **I/O と通信**　[Linux のカウンター](../scripts/v7/metrics.py)から、再生スレッドが読み取ったバイト数と回数、Host の論理 I/O とストレージに計上された読書き量を区別する。準備には WAV ヘッダーと試験用の設定、書き込みには照合ログを含む。通信量は同じネットワーク名前空間のループバックとその他の送受信量。ループバックに制御 API の通信を含む。単体構成で音声の LAN 転送はない。
- **割り込みと切替**　IRQ、softirq、CPU steal は OS 全体の差分で、他の処理の影響を受ける。自発・非自発のコンテキストスイッチは全 Host スレッドの合計で、計測器との同期を含む。カウンターの逆行やスレッド・ネットワーク機器の増減はエラーとする。

### V7-02　予備比較

**開発用 Linux と GitHub Actions の 2 CPU で、計 27 試行すべての PCM が一致した。** 1 曲 3 秒 × 4 形式で 12 秒、1,140,300 フレームずつ照合。各環境で順番を入れ替えて 3 方式を 3 組ずつ実行し、バッファ枯渇と意図しない停止は各 0 回。[試行別の全指標](evidence/v7-2027-01-01.csv)の `dev` は開発用 x86-64、ジョブ番号は [GitHub x86-64](https://github.com/apaapapapapa/audioos/actions/runs/53092692724/job/164407655423) と [GitHub ARM64](https://github.com/apaapapapapa/audioos/actions/runs/53092692724/job/164407655078) を表す。起動試験と音源の破損を検出する試験はこの 27 回に含まない。

両 CPU で再生スレッドの読み出しを調べたところ、再生区間では逐次が毎回 600 回・6,289,200 バイト、1 曲とアルバムは毎回 0 回だった。先読みでファイルの読み出しを準備中に移せた。OS が Host に計上したディスク読み取りは 3 方式とも 0 バイト。キャッシュが効かない場合や NAS からの読み取り負荷は未評価。

| GitHub の CPU | 方式     | 準備 CPU 時間 ms | 再生 CPU 時間 ms | 合計 CPU 時間 ms | 最大 RSS KiB |
| ------------- | -------- | ---------------: | ---------------: | ---------------: | -----------: |
| x86-64        | 逐次     |             0.61 |            21.17 |            21.78 |        4,611 |
| x86-64        | 1 曲     |             4.60 |            17.74 |            22.34 |        7,743 |
| x86-64        | アルバム |             4.07 |            17.67 |            21.74 |       10,585 |
| ARM64         | 逐次     |             0.39 |            11.73 |            12.12 |        3,885 |
| ARM64         | 1 曲     |             2.78 |             9.62 |            12.40 |        7,041 |
| ARM64         | アルバム |             2.37 |            10.44 |            12.81 |        9,891 |

各行は 3 試行の算術平均。合計は丸める前に計算した。再生中の平均 CPU 時間は両メモリ方式で短かったが、準備を含む合計は方式間で一貫した減少を示さなかった。最大 RSS はアルバム方式が最も大きかった。標準は逐次のままとし、音質の優劣は保留する。

### V7-03　本比較

[本比較のジョブ](https://github.com/apaapapapapa/audioos/actions/runs/53092692724/job/164408566525)では、単一の x86-64 ランナーで、30 秒 × 4 曲を 15 周する。1 試行は 30 分、60 曲、171,045,000 フレーム。逐次 → 1 曲 → アルバム、1 曲 → アルバム → 逐次、アルバム → 逐次 → 1 曲の 3 組、計 9 試行で 4 時間 30 分。標準設定を変える前に、組ごとの CPU、メモリ、I/O、通信、割り込み、切替、供給処理の p99.9・最大時間、最小バッファ残量と準備時間を照合する。短時間の差だけで採否を決めない。

**本比較の結果**　[9 試行の実測値](evidence/v7-compare-2027-01-01.txt)を確認した。全試行で PCM が一致し、枯渇と意図しない停止は各 0。最小残量は全体で 57.78 ms。再生区間のワーカーの読み取りは逐次で各 90,000 回、両 RAM 方式で各 0 回だった。このランナーでは 30 分の各試行で枯渇が再現しなかった。この 30 分の結果は V5・V7 の 8 時間判定には算入しない。

### V7-04　方式別の 8 時間連続試験

[Ubuntu の固定キット](ubuntu.md)では `python3 scripts/v5-v7/start.py v7-all` でアルバム RAM → 1 曲 RAM → 逐次の順に実行する。1 方式ごとに独立した 8 時間の記録を残し、全体と各方式の成否を 1 つの ZIP にまとめる。

**開発用 Linux x86-64 の初回結果**　逐次再生は 1 曲目、1 曲方式は 2 曲目で不合格。アルバム方式は 1 曲目までの記録で、8 時間の判定は保留。観測時間が限られており、方式間の安定性の優劣は未判定。

[区間別の測定値と枯渇ログ](evidence/v7-endurance-2027-01-01.txt)には、各曲の照合フレーム数、再生スレッドの読み出し回数、仮想出力の最小残量、供給不足の最長時間を記録した。各曲は 120 秒で、記録した全フレームが一致した。

| 方式     | 曲順 | 形式 kHz / bit |  フレーム | 読み出し回数 | 最小残量 ms | 枯渇回数 | 最長の供給不足 ms |
| -------- | ---: | -------------- | --------: | -----------: | ----------: | -------: | ----------------: |
| 逐次     |    1 | 44.1 / 16      | 5,292,000 |        6,000 |       0.000 |        1 |             4.648 |
| 1 曲     |    1 | 44.1 / 16      | 5,292,000 |            0 |      20.236 |        0 |             0.000 |
| 1 曲     |    2 | 48 / 16        | 5,760,000 |            0 |       0.000 |        1 |            87.371 |
| アルバム |    1 | 44.1 / 16      | 5,292,000 |            0 |       5.505 |        0 |             0.000 |

逐次再生と 1 曲方式の枯渇はいずれも仮想出力の空き待ち中だった。待機は順に 84.272 ms、167.218 ms で、直前の PCM 供給処理は 31.228 µs、14.592 µs。1 曲方式の 2 曲目では準備中に Linux が Host のディスク読み取りに 8,372,224 バイトを計上した。再生中は論理読み出しもディスク読み取りも 0 だった。先読みだけではこの環境の枯渇を解消できていない。待機が延びた原因は未確定。設定を維持し、連続運転できる別の Linux 環境でも再確認する。

[Linux 用の実行手順](../scripts/v7/README.md)に従い、同じ Host プロセスで 1 方式につき各曲 120 秒 × 4 曲 × 60 周。壁時計と単調時計の両方が 28,800〜28,830 秒、240 曲、2,736,720,000 フレーム、239 回のレート変更、処理時間 1,439,760 件を照合する。全 PCM の一致、枯渇・意図しない停止・記録欠落が各 0、保持 PCM の解放を確認して初めて、該当方式を合格とする。試験を分割して時間を足さない。短い予備試験、30 分の比較、V5 の成績はそれぞれ別に扱う。

リポジトリから再現する場合は V5 と同じ Linux 用のビルド環境を用意し、TCP 8787 を空ける。`pilot` を `compare` に変えると本比較、`endurance` に変えると 3 方式を各 8 時間ずつ順番に試す。1 方式だけの場合は `endurance --mode album` のように指定する。

```sh
bash scripts/v7/build.sh
python3 -B scripts/v7/test_v7.py
python3 -B scripts/v7/run_v7.py pilot
```

各試行の `phases.jsonl` に区間の生データ、`events.txt` と `times.bin` に V5 と同じ照合結果、`result.json` に指標が残る。毎曲の `progress.json` は途中経過。試行ごとに `summary.json` を更新し、成功時は `report.md` を出力する。結果 ZIP に音源を含めない。

### V7-05　1 月 2 日の手元試験

V5-14 と同じ環境で V7 の Host と仮想出力を使用した。`boot`（4 試行・延べ 16 曲）と `day`（19 試行・延べ 476 曲）は V5・V6 の項目も含めて全試行が合格。両 ZIP の `SHA256SUMS`、[試行の判定処理](../scripts/v5-v7/program.py)、`times.bin` の p99.9 と最大値、`events.txt` の最大曲間時間を再照合した。ここでは集計値だけを掲載する。

- **予備比較**　12 秒 × 3 方式 × 3 組。再生中のワーカーの論理読み出しは逐次で毎回 600 回、両 RAM 方式で毎回 0 回。Host のディスク読み取り計上は全方式で 0 バイト。これだけでは CPU キャッシュのヒット率は分からない。
- **4 曲 1 周**　各方式 1 回、各 480 秒、45,612,000 フレーム。1 曲方式とアルバム方式の順に、初回準備は 10.773／118.715 ms、曲間の最大は 80.273／3.265 ms、最小残量は 59.170／59.168 ms。1 曲方式で 192 kHz へ移る直前の準備に 77.707 ms を要した。曲間は計測器の待ちを含む。両方式とも再生中の読み出しはワーカーで 0 回、PCM 不一致・枯渇・意図しない停止は各 0。
- **判定範囲**　8 分の試行は各 3 境界すべてでレートが変わる。この試行では同形式のギャップレス再生、V7-04 の 8 時間、実機の音質を判定しない。1 月 1 日の別環境での枯渇記録は残す。

### V7-06　CPU キャッシュ比較用のキューの照合

[再利用間隔を変える 2 条件](cpu-cache.md)で、入力と出力の PCM と保持量を確認した。仮想出力による機能確認で、V7-04 の耐久試験には含めない。キャッシュミスの測定と音質判定は未実施。

### V7-07　書き込みの切り分けと P1 の短時間試験

[試験記録と実行手順](p1-measurements.md)に、V7-05 の書き込み量の内訳と、同じ固定キットで 120 秒ずつ行った 4 条件の対照実験を記録した。再生スレッドの書き込みは仮想出力の計測記録と一致。状態応答を外し計測記録をメモリに移した条件では、Host の再生区間のストレージ計上は 0 バイトだった。

[開発版の CI](https://github.com/apaapapapapa/audioos/actions/runs/53257262363)（`0fa3b002d1f6`）では x86-64 と ARM64 の両方で通常・Pure・再利用間隔の長短・プリフェッチの PCM を照合した。両環境とも全 5 試行で不一致と枯渇は各 0。キャッシュ性能の比較、D-100 の音質、V7-04 の耐久判定には算入しない。

### V7-08　WSL2 での開発版の機能確認

[WSL2 の 4 件の計測結果](p1-measurements.md#wsl2-での機能確認2027-年-1-月-2-日)（`6c9a0e21c795`）を再集計した。仮想 ALSA で 12 試行、61 曲分、5,140,800 フレームが一致。Pure、プリフェッチ、ページ固定を含めて枯渇・異常停止なし。I/O の未説明差分は 0。`probe --task-clock` はソフトウェア時計で 1 区間を取得。ハードウェア PMU の利用可否、キャッシュ性能、長時間の効果は保留する。

### V7-09 CPU 固定と USB IRQ の配置試験

[配置比較の手順](p1-placement.md)で、A は固定なし、B は再生スレッドだけを 1 個の論理 CPU に限定する。USB の割り込み先を試す場合は実機で再生 CPU を両条件とも同じにする。実機の配置変更・長時間の性能比較・音質は未評価。V7-04 の固定キットと標準条件は維持する。

[開発版 CI](https://github.com/apaapapapapa/audioos/actions/runs/53265828752)（`da03cffe8d2e`）の `affinity --quick` は x86-64 と ARM64 で各 1 組。両環境とも A は CPU 0〜3、B は CPU 3 のみ、Host メインは両条件で CPU 0〜3。仮想 ALSA、80 ms、各 4 秒、380,100 フレームずつ照合し、全件で枯渇 0。バッファ最小残量は x86-64 で 59.808 → 58.666 ms、ARM64 で 59.536 → 59.832 ms。短時間で増減の方向も異なるため固定は既定にしない。IRQ の変更・中断・復旧は模擬ファイルでの試験。

**V7-09-1　[WSL2 での CPU 固定試験](p1-measurements.md#wsl2-の-cpu-固定試験)**（2027 年 1 月 2 日、`34b803addc1d`）。固定なし → CPU 27 固定の順に各 4 秒。両条件で 380,100 フレームが一致し、枯渇・異常停止は各 0。再生スレッドの固定を確認した。再生中と準備込みで CPU 時間の増減が逆になったため、既定は固定なしを維持し、実機で反復する。USB IRQ の変更と音質は未評価。

## V1〜V5　機材を買う前の試験

開発用 PC の Linux 環境を使う。Windows なら WSL2 上の Ubuntu から始められる。仮想ネットワークの制御が必要な試験は、対象の機能が使える隔離した Linux 環境内で行う。基準音源は左右を識別できる、長さと値が既知のステレオ整数 PCM WAV。常用 4 形式は 44.1 / 16、48 / 16、96 / 24、192 / 24（kHz / bit）。

### V1　音声データの一致

`standalone` と `host-only` → Target の両経路で、元 WAV の PCM 部分と仮想 ALSA の出力を比べる。24 bit は 3 バイト詰めの `S24_3LE` と 4 バイト格納の `S24_LE` を区別する。左右、末尾の端数フレーム、一時停止と再開、非対応形式の扱いを調べる。

**合格条件**　両アーキテクチャ・両経路で常用 4 形式の不一致、欠落、重複が各 0。再開時も全フレームが一致し、非対応形式と出力先不通は明示的に失敗する。他の出力先には流さない。

### V2　汎用 ARM64 仮想マシン

[QEMU の virt](https://www.qemu.org/docs/master/system/arm/virt.html) で AArch64 Linux を起動し、ゲスト内で Host と Target の配布物を動かす。カーネル、CPU、メモリ、起動引数を残す。仮想 ALSA で V1 を再現し、[汎用 USB オーディオ機器](https://www.qemu.org/docs/master/system/devices/usb.html) で認識、取り外し、再接続を別に調べる。

**合格条件**　独立した起動 3 回すべてでサービスが立ち上がり、仮想 ALSA で V1 に合格。仮想 USB は対応する形式で認識・再生でき、取り外すとエラーを通知し、再接続後に再生を指示できる。[Raspberry Pi の機種別モデル](https://www.qemu.org/docs/master/system/arm/raspi.html) と区別し、Pi 5 の RP1 や D-100 固有の対応形式は実機で確認する。

### V3　Buildroot で起動可能な環境を作る

[Buildroot](https://buildroot.org/downloads/manual/manual.html) で QEMU 向けカーネルとルートファイルシステムを作り、ALSA、必要なドライバー、実行ファイルと起動設定を組み込む。Host 用と Target 用の設定、ビルド手順、起動ログ、イメージの識別情報を残す。現行配布物は既存 Linux に導入するアーカイブである。

**合格条件**　空のビルド出力先から再構築し、両役割で自動起動と既知 PCM の一致を確認する。保存した旧イメージに戻して同じ試験を通す。初回は復旧用の基準イメージを先に作る。Pi 5 用の移植と最適化は P1 以降で別途判定する。

### V4　通信障害と操作画面

Host と Target を異なる仮想ネットワーク環境に置く。ブラウザで iPad 用画面の選曲・操作を確認する。制御画面の切断、[netem](https://man7.org/linux/man-pages/man8/tc-netem.8.html) による片方向 20 ms の遅延、1% のパケット損失、Target 停止、音源共有の切断を一つずつ試す。遅延と損失は各 5 分間、試験用の通信路だけに加える。

**合格条件**　操作画面を 30 分切断しても 2 曲以上進み、再接続時に曲 ID・位置・再生状態が一致する。遅延と損失の試験では PCM の欠落・重複が各 0。Target 消失や読み出し不能が続いた場合は失敗を通知して安全に止まり、復旧後の再指示で一度だけ再生する。iPad の実際のスリープは P2 で検証する。

### V5　実時間 8 時間と OS 負荷

単体構成を基準に、実時間に合わせて PCM を消費する仮想出力を用意する。常用 4 形式を混ぜて 8 時間連続で流し、同形式の再オープン 100 回と異レート切替 50 回も試す。入力と出力を区間ごとに照合する。`null` への高速書き出しだけでは経過時間や枯渇を評価できない。

**合格条件**　壁時計の経過時間と処理フレーム数を確認し、不一致、バッファ枯渇、予期しない停止、再オープン・切替失敗が各 0。CPU 使用率、常駐メモリ、処理時間の 99.9 パーセンタイルと最大値、最小バッファ残量を記録する。先読みや配置を一つずつ変更し、同負荷で各 30 分を 3 組比較する。改善が再現しない変更は戻す。監視できなかった項目は未評価とする。

<a id="hardware-tests"></a>

## P0〜P5　実機の評価

V1〜V5 の合格後に P0 へ進む。仮想試験だけで USB の信号品質、電源ノイズ、クロック、実機のスケジューリング性能、音質を判定しない。

- **P0　手持ち PC と D-100**　Windows の純正再生と Linux の ALSA 直結を別々に記録する。44.1 kHz / 16 bit の基準 WAV を再生し、Linux で使える出力形式と実際の格納幅を特定する。XLR 測定のばらつきを記録する。Linux で再生経路が確立できなければ、購入を保留して形式・ドライバー・ケーブルを調べる。
- **P1　Raspberry Pi 5**　4 GB 版、純正 27 W 電源、ファン付きケース、32 GB microSD で約 3.0〜3.4 万円を見込む。Raspberry Pi OS Lite 64-bit、有線 LAN、標準 USB を基準にする。ローカルと NAS の同じ WAV を照合し、NAS から基準 PCM を 8 時間再生して音切れ、枯渇、意図しない停止・再接続が各 0。
- **P2　連続再生**　先読みと同形式の曲間連結を実機で検証する。分割した連続波形の 100 境界で欠落・重複が各 0 フレーム。iPad を 30 分スリープさせ、2 曲以上進み、復帰時の状態が一致する。
- **P3　出力段**　標準 USB と増設 USB の各々で直結・絶縁を比較する。電源、クロック、LAN、OS は一度に一つだけ変更し、USB 転送エラー、波形、VBUS、XLR 出力を別々に記録する。常用試験に合格した最小構成を採用する。
- **P4　必要時の専用化**　配線や給電の一体化は CM5 専用キャリア、拡張カードや大容量 RAM は自作 PC を検討する。P3 で残った課題が解消し、常用試験に再合格し、XLR に再現する悪化がなければ採用する。課題がなければ省く。
- **P5　Innuos Nazaré との比較**　同じ D-100、最終 USB ケーブル、マスター音源、音量、フィルターで、最終候補と Nazaré 本体の PreciseUSB を比較する。

**実機の常用試験**　常用 4 形式を混ぜて 8 時間、同形式の曲境界 100 回、異レート切替 50 回、再起動・USB 再認識を各 10 回行う。誤変換、音切れ、枯渇、認識失敗、曲頭欠落、意図しない再接続、ポップ音は各 0 件。予定した再ロック時間は別記する。

### P5 の判定

1. **測定**　XLR の左右別に残留雑音、THD+N、側帯波を比較する。指標ごとに同一機の再接続 5 組以上の最大絶対差と差の拡張不確かさの大きい方を判定幅とする。各機を日ごとに 5 回以上測り、中央値を 2 日間比較する。両日とも判定幅内または両日とも改善した項目を合格とする。再現する悪化は不合格、結果が割れた項目は保留する。
2. **試聴**　左右それぞれで機種間のレベル差を 0.1 dB 以内に合わせ、機種名と切替の手掛かりを隠す。ABX で 16 回中 12 回以上正解し、別の一対比較 16 組で 12 組以上自作機を選ぶ。同等票も分母に残す。別日に再度、両基準を満たす。
3. **結論**　常用試験、測定、識別、選好のすべてが合格した場合に、この再生系と試聴者の条件に限り目標達成とする。実機を比較できない場合や測定限界が不明な場合は保留する。

## 記録の残し方

条件や採否を変更したら、この文書の該当段階と更新履歴を一緒に更新する。V1〜V7 は同じ番号で記録し、実機は T01・T02（P0）、T03（P1・P2）、T04・T05（P3）、T06（構成比較・P4）、T07（P5）を使う。再試験には枝番を付ける。公開できる再現条件と集計値だけを残す。

```text
日付 / 試験 ID / 対象コミット / CI URL
目的 / 変更した 1 要因 / 固定条件
環境 / 再生経路 / 形式 / 時間 / 回数
期待値 / 観測値 / 未評価項目 / ログの参照先
判定 / 採用・保留・見送りの理由 / 次の試験
```

### 更新履歴

- 2027-01-02　V7-09-1 に WSL2 での CPU 固定の動作確認、区間別 CPU 時間、曲間と softirq の観測結果を記録。
- 2027-01-02　V7-08 に WSL2 の 4 件の結果、V7-09 に CPU 固定と USB IRQ の配置試験を追加。
- 2027-01-02　V7-07 に I/O の対照実験、Pure Playback Mode、CPU キャッシュの試験基盤と未評価項目を記録。
- 2027-01-02　V6-06 のアルバム交換と同形式の 100 境界の試験を記録。V7-04 の 3 方式を順番に実行する `v7-all` を追加。
- 2027-01-02　V5-14 の標準条件合格、V6-05 の回帰試験、V7-05 の短時間試験、V7-06 のキュー照合を記録。V7-04 の耐久判定を残し、[開発優先度と Pure Playback Mode](playback-plan.md)、[CPU キャッシュの比較試験](cpu-cache.md)を追加した。
- 2027-01-01　手元の Ubuntu 向けセットアップと V5〜V7 の試験一式を追加。V7 の 30 分比較を 9 試行とも照合し、8 時間の判定と区別して記録した。
- 2027-01-01　V7 の計測器、Linux 用試験一式、3 方式の予備比較と耐久試験の経過を追加した。V5 の試験条件と配布済みの一式は維持。
- 2027-01-01　V6 のメモリ再生と 3 方式の切替を実装し、配布物・Web・実時間の検証結果を追加。V5 は従来の試験一式で判定し、方式別の性能比較と耐久試験は V7 で行う。
- 2027-01-01　V5 の 4 条件の切替試験と負荷比較を記録。開発環境の切断による途中記録と 8 時間試験の合格条件を区別し、Linux 向けの試験一式を追加した。
- 2026-12-31　V5 を開始。実時間の仮想 ALSA、再オープン・レート切替、CPU 配置比較と 8 時間試験を追加。開発環境の枯渇を記録し、P0 は保留。
- 2026-12-31　V4-04・05 で Host の送信待ちを短縮。片方向 20 ms の遅延下で 5 分後の差と FIFO の供給不足を測定した。V5 は未着手。
- 2026-12-31　V4 で再接続時の再生位置を修正し、30 分切断、遅延・損失、Target 停止、音源共有切断を検証した。片方向 20 ms 遅延時の進行の遅れを記録。次は V5。
- 2026-12-31　V3 で Buildroot の Host・Target 用イメージを作成。2 環境で自動起動、PCM 一致、旧版への復旧を確認した。次は V4。
- 2026-12-31　V1 の不足 2 形式を追加し、両 CPU の結果を記録。V2 の汎用 ARM64 ゲストと USB 切断・再接続試験を追加し、2 環境の起動結果を記録した。
- 2026-12-31　V1〜V5 を追加。P0 の USB 互換性確認後に Pi 5 の購入を判断する。V1 の既存 CI と仮想 ALSA 単体試験の結果を分けて記録した。
