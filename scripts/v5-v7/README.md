# AudioOS V5〜V7　2027年1月2日の手元試験

**最初に同じフォルダーの AudioOS_V5-V7_guide.html を開いてください。** ブラウザでオフライン閲覧できます。実行はLinuxの端末で行います。

- Ubuntu 24.04のx86-64 / ARM64を想定。Python 3.10以上、libasound.so.2、/proc、TCP 8787、空きRAMとディスク各1 GiB以上を用意します。通常コースではコンパイル・ネット接続・管理者権限・DACは不要です。
- 実行中はAC電源でスリープと再起動を避けます。端末を閉じず、ほかの試験と並行実行しません。仮想化の影響を調べるため、まずPCに直接起動したLinuxで測定します。
- 以下は展開後、start.py のあるフォルダーで実行します。標準コースの音源時間は8時間21分1秒、追加診断は最大16分です。

```bash
python3 start.py check
python3 start.py day
```

事前に動作だけ見る場合は python3 start.py boot（16秒）。python3 start.py quick（5分1秒）で短時間の検査一式を実行できます。いずれも8時間試験の代用にはできません。

## V7の3方式を連続で測る

```bash
python3 start.py v7-all
```

アルバムRAM → 1曲RAM → 逐次の順に、各8時間・80 msで実行します。音源は計24時間で、別途準備・集計の時間がかかります。各方式の記録と判定を1つのZIPにまとめます。1方式がFAILでも次へ進み、全方式の合格で全体をPASSとします。中断やサスペンド検出時はINCOMPLETEで停止します。再試験は v7-album、v7-track、v7-streaming の該当する方式を最初から実行します。

- 別の端末から進捗を見るには python3 start.py status
- 停止はCtrl+C。異常中断後、ZIPがなければ python3 start.py collect
- コース一覧は python3 start.py list
- 終了後は results/ 日時-コース名.zip を確認。report.md、trials.csv、incidents.json と各記録が入ります。判定はPASS・FAIL・INCOMPLETEに分かれます。
- 追加の独立タイマーによる監視を外す場合は --no-timer を指定し、同条件で比較します。
- USB確認は独立した任意手順です。python3 usb.py は候補の表示だけを行います。試験用のカウンターPCMは実機に流さないでください。

## 配布物

packages 内のZIPはGitHub Actionsで生成した未変更のLinux試験配布物です。起動時に対象CPUのZIPと内容をSHA-256で検査し、実行時だけ専用ディレクトリに展開します。

- [V5キット](https://github.com/apaapapapapa/audioos/actions/runs/52987918683)　077424b30359ae31ecaa6e0d709fce3abb9f1ba3
- [V7キット](https://github.com/apaapapapapa/audioos/actions/runs/53092692724)　fa7c50a935c9bfc56ac2ef873812265c1e7a7ea7
- [判定基準](https://github.com/apaapapapapa/audioos/blob/f2dab5f33c815350438d2c27deb72e75e661b095/docs/d100-validation.md#v5-standalone)
- [前回の枯渇記録](https://github.com/apaapapapapa/audioos/blob/f2dab5f33c815350438d2c27deb72e75e661b095/docs/evidence/v7-endurance-2027-01-01.txt#L21-L31)

制御用スクリプトは今回の手元試験用です。入力は一時ディレクトリ内に生成します。V6の容量制限確認はV7のHostとV5の仮想出力を組み合わせ、残りのRAM確認はV7の計測器を利用します。アプリのバイナリを変更しません。測定ログには端末情報・経過時間・パスが含まれることがあります。外部への送信機能はありません。
