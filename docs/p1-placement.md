# P1　再生スレッドの CPU 固定と USB IRQ の比較

**既定は CPU 固定なし、IRQ 変更なし。** [V5 の配置比較](d100-validation.md#v5-standalone)では固定時にバッファの最小残量が減った。採用する CPU は機材ごとに決める。[短時間の CI 記録](d100-validation.md#v7-09-cpu-固定と-usb-irq-の配置試験)と [WSL2 での実測結果](p1-measurements.md#wsl2-の-cpu-固定試験)も参照する。まず再生スレッドの配置だけを比較し、USB の割り込み先を試すときは再生スレッドを同じ CPU にそろえる。コア隔離、リアルタイム優先度、governor は変更しない。

## 1. 仮想出力で CPU 固定を比較する

`v7-all` と同じマシンでは完了を待つ。別 PC の WSL2 でも短い機能確認ができる。[開発環境](ubuntu.md)で以下を実行する。ビルドと試験は一般ユーザーで行う。

```bash
bash scripts/p1/build.sh
python3 -B scripts/p1/bench.py affinity --quick
```

A はアルバム RAM・固定なし、B は同じ条件で再生スレッドだけを固定する。短縮版は各 4 秒で 1 組。許可されている論理 CPU が 2 個以上必要。省略時は許可リストの最大番号を B に使う。これは動作確認用の選び方で、性能を保証しない。WSL2 の番号はゲストから見た CPU を示す。

`target/p1/affinity-*.zip` の `report.md` と `summary.json` を確認する。Host のメインスレッドの許可リストを維持し、開始・終了時に再生スレッドの実際の許可リストが計画と一致すること、PCM の一致、枯渇 0、終了時の解放を確認する。1 個に限定されている環境では比較を開始しない。

実機 Linux で候補を選ぶときは、以下の一覧と、負荷、SMT、電源・温度を確認する。

```bash
lscpu -e=CPU,CORE,SOCKET,ONLINE
python3 -I -B scripts/p1/irq.py show
```

以下は再生 CPU を 4 に決めた場合の例。実機の許可リストに合わせて変更する。各 30 分を AB・BA・AB の 3 組、別日に BA・AB・BA で行う。どちらも音源時間は 3 時間。PMU を使う場合は先に [probe](p1-measurements.md) を確認し、両日とも `--no-pmu` を外す。CPU 配置の比較だけなら PMU は不要。

```bash
python3 -B scripts/p1/bench.py affinity --worker-cpu 4 --no-pmu
python3 -B scripts/p1/bench.py affinity --worker-cpu 4 --no-pmu --reverse
```

- `affinity` では B だけに `--worker-cpu` を適用する。ほかの比較では両条件に同じ固定を適用する。違う CPU の結果は組にしない。
- [観測処理](../scripts/p1/placement.py)はキュー投入前と終了確認後に差分を取る。準備・曲間を含む。移動は再生 TID の `se.nr_migrations`、自発・非自発切替は同 TID の `status` に基づく。
- `placement.interrupts` は `/proc/interrupts` の番号付き行、`softirqs` は `/proc/softirqs` の全種別を論理 CPU 別に合計する。各 CPU で動く他の処理も含む。報告表は A・B とも候補 CPU の値。OS 全体の既存指標は別欄に残す。読み取り不可、対応行の変化、逆行は `unavailable` に記録し、欠測をゼロとして比較しない。
- 移動の削減と、供給時間 p99.9・最大、最小残量、準備を含む負荷を分けて評価する。測定項目が欠けた場合はその効果を保留する。短縮版の PASS だけで採用しない。

## 2. 通常の Host で再生スレッドを固定する

[Host の設定例](../host-os/overlay/etc/audioos/host.env.example)にある `AUDIOOS_WORKER_CPU=4` を対象 CPU に合わせて指定し、Host を再起動する。単体・Host 専用とも有効。解除する場合は設定行を削除し、再起動する。Target の出力スレッドは対象外。

[再生スレッド自身](../host-os/runtime/src/playback/affinity.rs)が Linux の [sched_setaffinity](https://man7.org/linux/man-pages/man2/sched_setaffinity.2.html) で継承した許可リストを 1 個に絞り、読み戻す。形式不正、範囲外、許可外または設定失敗なら HTTP 待受前に起動を中止する。ほかのタスクが同じ CPU を使うことはある。

## 3. PCI xHCI の IRQ を観測する

この手順は **実機 Linux の USB オーディオ用**。仮想 ALSA の試験は USB 転送を発生させない。実機では [D-100 の接続確認](d100-validation.md#hardware-tests)を済ませ、通常の試聴用音源を使う。テスト用カウンター PCM を流さない。

`irq.py show` は読み取り専用。ALSA カード番号、PCI コントローラー、MSI / MSI-X の IRQ 番号、許可 CPU、実効 CPU、論理 CPU ごとの累積回数を表示する。再生前後で増えるベクトルを調べる。一覧が空ならカードや PCI 経路を確認する。WSL2、非 PCI コントローラー、共有 IRQ や判別できない構成での変更には対応しない。

**同じコントローラーにある他の USB 機器にも影響する。** キーボードやストレージ等の接続先を確認する。番号は再起動や再接続で変わり得るため、前回の値をそのまま使わない。

以下はカード 2、IRQ 126、再生 CPU 4、割り込み先 CPU 6 の例。実機の値に置き換え、Host の再生 CPU を上の手順で固定する。`--worker-cpu` は IRQ ツールが別コアか確認するために使う。稼働中の Host の CPU 設定は変更しない。

```bash
route=(--card 2 --irq 126 --worker-cpu 4 --irq-cpu 6)
python3 -I -B scripts/p1/irq.py plan "${route[@]}"
python3 -I -B scripts/p1/irq.py observe "${route[@]}" --seconds 60
```

`plan` と `observe` は読み取り専用。経路、現在の配置、変更先を照合する。`observe` は現在の割り込み先のまま指定秒数の増分を出す。CPU 番号が異なっても同じ物理コアの SMT 兄弟なら変更先から除外する。irqbalance が稼働中なら `hold` は中止する。サービスの停止や永続設定の変更は行わない。

## 4. 1 本だけ一時変更し、復旧を確認する

内容を確認した [irq.py](../scripts/p1/irq.py) の `hold` と `restore` だけに管理者権限を使う。実際に変更するコマンドは次の 1 行。標準は 60 秒、指定範囲は 1〜3,600 秒。

```bash
sudo /usr/bin/python3 -I -B scripts/p1/irq.py hold "${route[@]}" --seconds 60
```

指定ベクトルの [smp_affinity_list](https://docs.kernel.org/core-api/irq/irq-affinity.html) を退避し、書き込み後に許可リストと `effective_affinity_list` の両方を検査する。カーネル管理の IRQ などで拒否された場合は中止する。1 秒ごとに経路と設定を確認する。出力は 1 行ごとの JSON。対象ベクトルの `irq_delta` が変更先に移ったことを確認する。実効 CPU 以外への配送がある場合（`outside_effective` が正）は試行を失敗とする。`active=false` の区間は評価に使わない。割り込み回数には同じコントローラーの他機器も含まれる。

終了、Ctrl+C、TERM、HUP、測定失敗時は元の許可リストへの復旧を試みる。`restored` と `effective` を確認する。元の許可リストが複数 CPU の場合、復旧後の実効 CPU は以前と異なる場合がある。比較前に再確認し、条件がそろわない組は除外する。

強制終了や復旧失敗で `/run/audioos-p1-irq.json` が残った場合は、接続と設定を確認して同じ起動中に以下を実行する。記録が残っている間は新たな変更を拒否する。

```bash
sudo /usr/bin/python3 -I -B scripts/p1/irq.py restore
```

別の処理が許可リストを変更した場合、起動 ID・PCI デバイス・IRQ の対応が変わった場合は上書きしない。記録と現在値を照合する。IRQ 番号だけを頼りに強制復旧しない。

実測では CPU 固定と他の条件を維持し、A を `observe`、B を `hold` として同じ曲・区間を AB・BA・AB 順で比較する。再生開始と観測開始は手動。各条件の開始・終了時刻、実効 CPU、IRQ 増分、XRUN、ドロップ、再接続、操作応答を記録する。効果の再現、耐久性、音質は別々に判定する。
