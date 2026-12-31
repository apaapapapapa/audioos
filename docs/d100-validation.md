# D-100 用 USB トランスポートの試作・評価計画

**V1〜V3 に合格。次は V4 の通信障害と操作画面の試験。** V4・V5 と P0〜P5 は未評価。仮想試験 V1〜V5 の追加機材費は 0 円。P0 で手持ちの PC と LUXMAN D-100 CENTENNIAL を USB 直結し、Linux で再生できる形式と測定の基準を確認してから Raspberry Pi 5 を発注する。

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
- **以前の結果**　[初回 CI](https://github.com/apaapapapapa/audioos/actions/runs/52053863452) の対象は 44.1 / 16、96 / 24、192 / 32。仮想 ALSA 単独での同形式再オープン 100 回と異レート切替 50 回は補助記録。V5 の実時間試験、P2 の曲間連結は未評価。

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
- GitHub では [V2 ARM64 guest](https://github.com/apaapapapapa/audioos/actions/workflows/v2.yml) の「Run workflow」で再試験できる。`scripts/v2/` または V2 ワークフローの変更を main に反映したときも実行する。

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

- [OS のビルド](../scripts/v3/base.sh)は Buildroot 2026.11 の配布ファイルと取得したソースのハッシュを検証する。[Buildroot 設定](../scripts/v3/audioos_defconfig)と[カーネル設定](../scripts/v3/linux.config)から Linux 6.18.7、systemd、ALSA を用意する。USB Audio、xHCI、virtio のブロックデバイスと乱数デバイス、ext4 は組み込み必須。再ビルド時に再利用するのはソースのダウンロードキャッシュ。並列数は `JOBS` で指定できる。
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

条件や採否を変更したら、この文書の該当段階と更新履歴を一緒に更新する。V1〜V5 は同じ番号で記録し、実機は T01・T02（P0）、T03（P1・P2）、T04・T05（P3）、T06（構成比較・P4）、T07（P5）を使う。再試験には枝番を付ける。公開できる再現条件と集計値だけを残す。

```text
日付 / 試験 ID / 対象コミット / CI URL
目的 / 変更した 1 要因 / 固定条件
環境 / 再生経路 / 形式 / 時間 / 回数
期待値 / 観測値 / 未評価項目 / ログの参照先
判定 / 採用・保留・見送りの理由 / 次の試験
```

### 更新履歴

- 2026-12-31　V3 で Buildroot の Host・Target 用イメージを作成。2 環境で自動起動、PCM 一致、旧版への復旧を確認した。次は V4。
- 2026-12-31　V1 の不足 2 形式を追加し、両 CPU の結果を記録。V2 の汎用 ARM64 ゲストと USB 切断・再接続試験を追加し、2 環境の起動結果を記録した。
- 2026-12-31　V1〜V5 を追加。P0 の USB 互換性確認後に Pi 5 の購入を判断する。V1 の既存 CI と仮想 ALSA 単体試験の結果を分けて記録した。
