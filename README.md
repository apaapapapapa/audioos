# AudioOS

iPad から操作するヘッドレス USB ネットワークトランスポートです。Host OS が再生を管理し、Target OS が DAC 直前の受信と出力を担当する 2 台構成を目指しています。

**現在動作するのは無音の再生シミュレーターと、同一マシン上での受信テストです。** OS 用に作成するのは Linux に組み込むファイル一式です。起動用イメージ、NAS からの音源取得、音声のデコードと機器間伝送、USB DAC 出力はまだ実装していません。

## パッケージ構成

[Cargo workspace](Cargo.toml) の 3 パッケージを個別にビルドできます。操作用の [PWA](web/) は pnpm と Vite+ で別にビルドし、どちらの OS パッケージにも含めません。

| パッケージ                       | 成果物                               | 現在の責務                                                                                                |
| -------------------------------- | ------------------------------------ | --------------------------------------------------------------------------------------------------------- |
| [Host OS](host-os/)              | `audioos-host` と systemd ユニット   | iPad からの操作を受け、再生エンジンを呼び出す。Axum と Tokio による HTTP API と SSE を提供                |
| [Target OS](target-os/)          | `audioos-target` と systemd ユニット | 受信したテストデータを破棄してバイト数を返す。Web サーバー、楽曲 DB、再生キューを持たない                 |
| [再生エンジン](playback-engine/) | `audioos-playback-engine` ライブラリ | キュー、再生・一時停止・停止、経過時間、曲の境界を管理。Host にリンクし、独立した常駐プロセスは起動しない |

### 実装先の選び方

- **操作端末** は `web/src/` で画面描画と操作を扱います。曲名の検索は端末内の IndexedDB と idb で処理します。
- **Host** の API と外部サービス連携は `host-os/runtime/` に置きます。音源取得や出力先との接続はここで組み立て、曲順や時間に関する判断はエンジンに委ねます。
- **再生エンジン** の処理は `playback-engine/src/` に置きます。現在は Rust 標準ライブラリだけを使います。将来の先読みやデコードも HTTP や DAC ドライバーから独立して検証できるようにします。
- **Target** の受信処理、将来の出力用バッファと USB DAC ドライバー連携は `target-os/runtime/` に置きます。Host のコードをリンクせず、受け取ったデータの出力に専念させます。
- **OS 固有の設定** はそれぞれの `overlay/` に、Linux のルートからの相対パスで置きます。生成ファイルはソースに混ぜません。

## ローカル起動

Node.js は `.node-version`、pnpm は `package.json` の `packageManager` に指定した版を使います。Rust は rustup と OS に合ったリンカーを用意してください。ツールチェーンは `rust-toolchain.toml` で指定しています。

リポジトリのルートで依存関係をインストールし、制御 API を起動します。

```sh
pnpm install --frozen-lockfile
pnpm host
```

既存の `pnpm transport` も Host を起動します。別のターミナルで次を実行し、表示されたローカル URL を開きます。PWA の動作確認には Target は不要です。

```sh
pnpm dev
```

1. 「接続中」を確認し、曲名の先頭を入力して選曲します。全角・半角と英字の大小を正規化します。
2. 「同期を休止」で状態通知を切断します。画面の時計は止まり、Host では曲の進行が続きます。
3. 「再接続」を押すと現在位置を取得します。ページを閉じて再度開いても、プロセスが動作していればキューが残ります。

### Host と Target の疎通確認

同じマシンの別のターミナルで `pnpm target` を起動し、待ち受け開始後に `pnpm check:target` を実行します。

Host の診断コマンドは `127.0.0.1:8788` に 4,096 バイトのゼロデータを 1 回だけ送り、Target の受信バイト数と照合します。通常の再生操作ではこの接続は発生しません。実際の音声転送方式は未決定です。

## パッケージのビルド

| 用途             | コマンド                                                                               |
| ---------------- | -------------------------------------------------------------------------------------- |
| Host OS 用       | `bash scripts/package-os.sh host` または `pnpm package:host`                           |
| Target OS 用     | `bash scripts/package-os.sh target` または `pnpm package:target`                       |
| 再生エンジン単体 | `cargo build --locked --release -p audioos-playback-engine` または `pnpm build:engine` |
| PWA              | `pnpm build`                                                                           |

Linux 上で Bash、GNU tar、gzip を使います。OS 用のアーカイブは既定で `target/os/host-os-<triple>.tar.gz` と `target/os/target-os-<triple>.tar.gz` に出力します。`target/` は Cargo のビルド出力先です。各アーカイブには `/usr/bin/` の実行ファイルと `/usr/lib/systemd/system/` の対応サービスが入ります。ビルド中にシステムへのインストールやサービスの起動は行いません。

64 ビット ARM Linux 用の Target は、x86-64 Linux からもクロスビルドできます。

```sh
rustup target add aarch64-unknown-linux-musl
CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_LINKER=rust-lld \
  bash scripts/package-os.sh target aarch64-unknown-linux-musl
```

## PWA の確認

API を起動したまま、開発サーバーとは別のポートで本番ビルドを確認できます。

```sh
pnpm build
pnpm preview
```

本番ビルドでのみ Service Worker を登録します。初回読み込み後はオフラインでも画面を開いて曲名を検索できます。再生操作には制御 API への接続が必要です。キャッシュ対象は画面の静的ファイルに限定し、`/api/` は対象外です。

iPad で使う場合は、信頼できる LAN 内で `web/dist/` を HTTPS サイトのルートに配信し、同一オリジンの `/api/` を制御 API へ転送します。SSE の応答はバッファリングせずに中継します。Safari からホーム画面に追加できます。

制御 API はローカル開発用に `127.0.0.1:8787` で待ち受けます。認証は未実装です。外部へ公開せず、別端末からの利用時は API と同一ホストのリバースプロキシ等でアクセスを制限してください。

## 制御 API

| リクエスト          | 動作                                                                             |
| ------------------- | -------------------------------------------------------------------------------- |
| `GET /api/status`   | 現在の曲 ID、経過時間、長さ、再生状態を取得                                      |
| `GET /api/events`   | 接続時、操作時、曲の境界で状態を通知。定期ポーリングは行わない                   |
| `PUT /api/queue`    | キューを置き換え、0 始まりの `index` から開始                                    |
| `POST /api/command` | JSON 文字列の `"play"`、`"pause"`、`"stop"` を受け取る。停止時はキュー先頭に戻る |

更新系リクエストは `Content-Type: application/json` を指定します。キューは 1〜256 曲、各曲の長さは 1〜86,400,000 ミリ秒です。次の例は 10 秒後に曲が切り替わります。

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

```sh
pnpm check
pnpm test
pnpm build
cargo fmt --all --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
bash scripts/check-packages.sh
```

Vite+ で整形・Lint・型を確認し、Vitest で検索とキューの変換を検証します。ビルド時に配信ファイルの gzip 圧縮後の合計が JS 50,000 バイト（Service Worker 込み）、CSS 15,000 バイトを超えると失敗します。Rust 側では、再生時刻の遷移、不正なキューの拒否、待機時の通知を検証します。

`check-packages.sh` は Linux で `systemd-analyze` を使います。Host が Target をリンクしていないこと、現在の Target と再生エンジンが Rust 標準ライブラリだけで動くことを確認します。次に Host と Target のアーカイブを作成して一時ディレクトリへ展開します。各サービス定義を検証し、展開した実行ファイル同士の疎通を確認します。手動の Target が起動中の場合は先に終了してください。

## バージョン管理

[CI and release](.github/workflows/ci.yml) は Pull Request と `main` への push で Web と Rust の検証を並列実行します。`main` への push で両方が成功すると [semantic-release](release.config.mjs) が前回のタグ以降のコミットを解析します。

| コミットの例                                                  | リリースへの影響 |
| ------------------------------------------------------------- | ---------------- |
| `fix: restore playback position`、`perf: reduce idle wakeups` | パッチ           |
| `feat: support FLAC playback`                                 | マイナー         |
| 本文の独立した段落に `BREAKING CHANGE: ...`                   | メジャー         |
| `chore:`、`refactor:`、`docs:`、`test:`、`ci:` のみ           | 発行なし         |

初回のリリース対象変更は `v1.0.0` になります。Squash merge の場合は最終コミットのメッセージに上記の形式を使います。リポジトリ全体で Git タグ `vX.Y.Z` と GitHub Releases を共有します。Cargo の `0.0.0` は非公開クレート用の固定値です。npm や crates.io へのパッケージ公開、バージョン更新コミットは行いません。
