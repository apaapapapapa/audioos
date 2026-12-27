# AudioOS

iPad から操作する、ヘッドレス USB ネットワークトランスポートの開発プロジェクトです。検索と画面描画は操作端末で行い、トランスポートが再生キューと進行を管理します。

**現在は無音のシミュレーターです。** 4 曲分の架空のメタデータを使い、DAC や NAS がなくても操作と通信を確認できます。音源の取得・デコード、RAM 先読み、ALSA / ASIO での実出力は未実装です。

## ローカル起動

Node.js は `.node-version`、pnpm は `package.json` の `packageManager` に指定した版を使います。Rust は rustup と OS に合ったリンカーを用意してください。ツールチェーンは `rust-toolchain.toml` で指定しています。

リポジトリのルートで依存関係をインストールし、制御 API を起動します。

```sh
pnpm install --frozen-lockfile
pnpm transport
```

もう一つのターミナルで次を実行し、表示されたローカル URL を開きます。

```sh
pnpm dev
```

1. 「接続中」を確認し、曲名の先頭を入力して選曲します。全角・半角と英字の大小を正規化します。
2. 「同期を休止」で状態通知を切断します。画面の時計は止まり、トランスポートでは曲の進行が続きます。
3. 「再接続」を押すと現在位置を取得します。ページを閉じて再度開いても、プロセスが動作していればキューが残ります。

## 構成

| 場所                      | 技術                                    | 責務                                                                                     |
| ------------------------- | --------------------------------------- | ---------------------------------------------------------------------------------------- |
| `web/`                    | SolidJS、TypeScript strict、CSS Modules | UI、端末内の曲名検索、操作と経過時間表示                                                 |
| `web/src/catalog.ts`      | IndexedDB、idb                          | サンプルの保存と前方一致検索。ストレージが利用できないときはメモリ上のサンプルに切り替え |
| `crates/player/`          | Rust 標準ライブラリ                     | 外部依存のない再生キューと単調時計による位置計算                                         |
| `crates/transport/`       | Axum、Tokio current_thread              | JSON API と SSE による状態通知。UI の静的配信とライブラリ検索は担当しない                |
| `scripts/build-shell.mjs` | Node.js                                 | 本番用 Service Worker の生成と gzip サイズの検査                                         |

初期構成では全文検索ライブラリや常駐の検索用 Worker を導入していません。データ量が増えたら実測し、必要な処理だけを分離します。将来の音声出力スレッドは HTTP 処理と分離し、事前に確保したバッファから音声を受け取る設計です。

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
cargo build --release --locked -p audioos-transport
```

Vite+ で整形・Lint・型を確認し、Vitest で検索とキューの変換を検証します。ビルド時に配信ファイルの gzip 圧縮後の合計が JS 50,000 バイト（Service Worker 込み）、CSS 15,000 バイトを超えると失敗します。Rust 側では、再生時刻の遷移、不正なキューの拒否、待機時の通知を検証します。

## バージョン管理

[CI and release](.github/workflows/ci.yml) は Pull Request と `main` への push で Web と Rust の検証を並列実行します。`main` への push で両方が成功すると [semantic-release](release.config.mjs) が前回のタグ以降のコミットを解析します。

| コミットの例                                                  | リリースへの影響 |
| ------------------------------------------------------------- | ---------------- |
| `fix: restore playback position`、`perf: reduce idle wakeups` | パッチ           |
| `feat: support FLAC playback`                                 | マイナー         |
| 本文の独立した段落に `BREAKING CHANGE: ...`                   | メジャー         |
| `chore:`、`docs:`、`test:`、`ci:` のみ                        | 発行なし         |

初回のリリース対象変更は `v1.0.0` になります。Squash merge の場合は最終コミットのメッセージに上記の形式を使います。リポジトリ全体で Git タグ `vX.Y.Z` と GitHub Releases を共有します。Cargo の `0.0.0` は非公開クレート用の固定値です。npm や crates.io へのパッケージ公開、バージョン更新コミットは行いません。
