# Ubuntu での試験と開発

Ubuntu 24.04 LTS の 64 bit 版（x86-64 / ARM64）を基準にします。スクリプトは Ubuntu 24.04 以降で実行できます。仮想環境の影響を切り分ける最初の測定には、PC に直接起動した Ubuntu を使います。WSL、VM、コンテナの結果は別に保存してください。

## 1. 試験の準備

[リポジトリ](https://github.com/apaapapapapa/audioos)をクローンするか、[ソース一式](https://github.com/apaapapapapa/audioos/archive/refs/heads/main.zip)をホームフォルダー配下に展開します。以下はすべて `README.md` と `scripts/` があるディレクトリで、一般ユーザーの Bash から実行します。全体に `sudo` を付けないでください。

```bash
bash scripts/ubuntu.sh test --dry-run
bash scripts/ubuntu.sh test
python3 scripts/v5-v7/start.py boot
```

- 1 行目は予定を表示するだけです。APT が解決する間接依存は表示に含まれません。
- 2 行目は [試験一式](../scripts/v5-v7/)の SHA-256 を照合し、Python 3 と ALSA ランタイムの不足分だけを APT で補います。両方あればネット接続や管理者権限は不要です。続けて、CPU、仮想 ALSA、ホストの実行条件、空き容量、TCP 8787 を確認します。長時間試験は起動しません。
- 3 行目は V5 と V7 を仮想出力で起動します。音源時間は合計 16 秒です。全体が `PASS` になってから次に進んでください。実機にカウンター PCM を出力しません。DAC は外したままで構いません。

[詳細手順書](../scripts/v5-v7/AudioOS_V5-V7_guide.html)は手元のブラウザで開けます。従来の単体配布 ZIP に対応した記載です。手順書にある `python3 start.py …` は `scripts/v5-v7/` 内での表記です。今回の ZIP と GitHub では以下のようにリポジトリ直下から指定できます。内側の `packages/` の ZIP は展開しないでください。

## 2. 1 月 2 日の標準コース

AC 電源、スリープしない設定、空きメモリとディスク各 1 GiB 以上、連続して使える約 9 時間を確保します。他の Host、ビルド、負荷試験を止め、端末を開いたまま実行してください。OS の設定は自動で変更しません。

```bash
python3 scripts/v5-v7/start.py day
```

1. V5 の起動、再オープン 100 回とレート切替 50 回、80 ms・CPU 固定なしの 8 時間連続再生を確認します。
2. V6 の容量超過、RAM 保持・解放と再生を確認します。
3. V7 の 3 方式の予備比較と、1 曲 RAM・アルバム RAM の各 8 分を測定します。各 RAM 試験で 80 ms のバッファが枯渇した場合は、該当方式の 500 ms 条件を別に記録します。元の不合格は残ります。

通常の音源時間は 8 時間 21 分 1 秒です。追加測定は最大 16 分で、別途準備と集計に時間がかかります。V5 の連続試験は枯渇時に早く終了する場合があります。標準コースに V7 の方式別 8 時間試験は含みません。

### V7 の 3 方式を各 8 時間、順番に実行する

`boot` の確認後、リポジトリ直下で次の 1 行を実行します。すでに `day` を終えた場合も同じ手順です。

```bash
python3 scripts/v5-v7/start.py v7-all
```

アルバム RAM → 1 曲 RAM → 逐次の順に、固定キットの単体 Host、仮想 ALSA、80 ms で測定します。音源は計 24 時間です。準備と集計の時間も見込んでスリープや再起動を避けてください。方式ごとに新しい Host を起動し、結果を 1 つの ZIP にまとめます。

- 各方式の結果を保存してから次へ進みます。1 方式で枯渇などの失敗が起きても残りを試し、全方式が合格した場合のみ全体を `PASS` とします。
- 中断やサスペンド検出時は `INCOMPLETE` で終了します。完了した方式の判定は保持します。該当方式の再試験には、末尾の `v7-all` を `v7-album`、`v7-track`、`v7-streaming` のいずれかに置き換えてください。
- [判定基準](d100-validation.md#v7-comparison)と[開発版のキュー交換・ギャップレス試験](playback-plan.md)を分けて確認してください。固定キットの実行ファイルはソースの変更では更新されません。

### 進捗・停止・記録

別の端末で同じディレクトリから `python3 scripts/v5-v7/start.py status` を実行します。停止は元の端末で Ctrl+C を押します。異常終了で ZIP がなければ、次のセッションを開始する前に `python3 scripts/v5-v7/start.py collect` を使います。

`scripts/v5-v7/results/` の日時とコース名が付いた ZIP を保存します。`report.md` で工程ごとの成否、`trials.csv` で数値、`incidents.json` で枯渇時の状態を確認します。`INCOMPLETE` は未完了です。8 時間の判定では中断した試行を合算しません。ログには端末情報やパスが含まれます。結果は Git の対象外で自動送信しません。

### 追加コース

- 短時間の通し確認には `python3 scripts/v5-v7/start.py quick` を使います。音源時間は 5 分 1 秒です。
- 枯渇の原因を調べる場合は `bash scripts/ubuntu.sh test --control` の後、`python3 scripts/v5-v7/start.py control` で Host を通さず 2 分間測定できます。仮想出力は共通で、この結果だけで原因は確定しません。
- コース一覧は `python3 scripts/v5-v7/start.py list` で確認できます。実機 USB の確認は独立した任意手順です。

## 3. 開発環境を作る

試験だけならこの節は不要です。開発を継続する場合は Git でクローンした作業ツリーを推奨します。ZIP でも同じセットアップを実行できます。初回にはインターネット接続と、システムパッケージが不足している場合に限り APT の権限が必要です。

```bash
bash scripts/ubuntu.sh dev --dry-run
bash scripts/ubuntu.sh dev
source .audioos/env.sh
cargo test --workspace --locked
pnpm check
pnpm test
pnpm build
```

- システム依存は Ubuntu の APT で管理します。古いパッケージを一括更新する処理や外部リポジトリの追加はありません。
- Rust は既存の rustup を優先し、不足時は Ubuntu の rustup パッケージを使います。[rust-toolchain.toml](../rust-toolchain.toml) のチャンネル、プロファイル、コンポーネントを読み、Cargo は `--locked` で依存を取得します。指定は stable で、Rust のパッチ版は固定されていません。
- Node.js は [.node-version](../.node-version) と一致する既存環境を優先します。必要なら fnm で取得します。fnm がない場合だけ [versions.env](../scripts/versions.env) の指定版を Cargo でプロジェクト内に導入するため、初回はビルドに時間がかかります。
- pnpm は [package.json](../package.json) の指定版を使います。不足時は npm で `.audioos/` 以下に導入します。フロントエンドは `pnpm install --frozen-lockfile` で準備します。
- Python の依存はブラウザ試験用の Playwright と、静的解析・整形のツールだけです。[pyproject.toml](../pyproject.toml) と [uv.lock](../uv.lock) で固定し、`--browser` または `--lint` を付けたときに uv で `.venv/` に導入します。uv がないか指定版と異なる場合は、公式インストーラーで `.audioos/` 以下に導入します。ほかのスクリプトは標準ライブラリだけを使います。

ログイン設定やグローバル npm、システム Python は書き換えません。新しい端末ではリポジトリ直下で `source .audioos/env.sh` を実行します。ディレクトリの移動、ツールの指定変更、依存の更新後は、必要なオプションを付けて `dev` を再実行します。環境ファイルには最後に選んだ構成が反映されます。試験用の固定バイナリは再ビルドしても変わりません。開発中の変更の確認には [ソースから行う試験](../README.md#テストとビルド)を使います。

### 必要な機能だけを追加する

```bash
bash scripts/ubuntu.sh dev --vm --browser --network --lint
source .audioos/env.sh
```

- `--vm` は V2 / V3 の AArch64 ターゲット、クロスコンパイラ、QEMU、Buildroot 用の依存を追加します。空白のないパスを使用してください。イメージの作成や起動は別途 [V2](d100-validation.md#v2-qemu)・[V3](d100-validation.md#v3-buildroot) の手順で行います。
- `--browser` は [V6 の CI](../.github/workflows/v6.yml) と同じ [uv.lock](../uv.lock) の Playwright を `.venv/` に導入します。`V4_CHROMIUM` または既存の Google Chrome があれば使い、なければ Playwright の管理機能で Chromium と必要な APT 依存を準備します。起動も確認します。
- `--network` は V4 の音源共有切断試験用に SSHFS と SFTP サーバー部品を追加します。ネットワーク設定は変えません。実際の [V4](d100-validation.md#v4-lan) の隔離試験にはネットワーク名前空間、非対話の sudo、音源切断試験には FUSE も必要です。セットアップは sudo 設定を変更しません。
- `--lint` は Python・Bash・C・GitHub Actions の静的解析と整形のツールを `.venv/` に導入します。`bash scripts/lint.sh` で確認し、`bash scripts/lint.sh --fix` で整形します。

## うまくいかないとき

- APT で rustup が見つからない場合は `apt-cache policy rustup` と Ubuntu の universe の有効状態を確認します。既存の rustc / cargo と競合する場合は APT が削除を伴う操作を拒否します。既存環境の所有元を確認してから再実行してください。
- 8787 が使用中なら `ss -ltn 'sport = :8787'` で確認します。別の試験を起動中なら終了を待ってください。
- バイナリを実行できないときは、Linux のホーム配下の実行可能なファイルシステムに再展開します。SHA-256 が一致しない場合は、元の配布物とローカル変更を確認してください。
- 開発ツールが見つからない場合は `source .audioos/env.sh` 後に `rustc --version`、`node -v`、`pnpm --version` を確認します。Rust、Cargo、npm、Playwright のユーザーキャッシュは各マネージャーで管理します。
