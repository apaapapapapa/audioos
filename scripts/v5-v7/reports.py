"""Human-readable evidence, including time-aligned underruns, in a single portable ZIP."""
import csv
import hashlib
import json
import zipfile
from pathlib import Path
from support import read, save
from program import CASES, specs, rows
from observe import incidents

TRIAL_KEYS = ("mode", "buffer_ms", "tracks", "frames", "samples", "same_format_reopens", "rate_changes",
              "monotonic_s", "wall_s", "shortages", "min_buffer_ns", "max_starvation_ns",
              "service_p999_ns", "service_max_ns", "max_reopen_gap_ns", "cpu_percent",
              "peak_rss_kib", "max_pcm_bytes", "pcm_mismatches", "unexpected_stops", "result")


def try_read(f):
    try:
        return read(f)
    except (OSError,ValueError):
        return {}


def progress(folder, key):
    drained = sum(len(rows(folder/"data"/n)) for n,*_ in specs(key))
    expected = sum(len(ids) for _,_,_,ids,_ in specs(key))
    return f"{drained}/{expected} 曲完了"


def report(root, state):
    env = state["environment"]
    table, trials, failures, reasons = [], [], [], []
    for stage in state["stages"]:
        key, dest = stage["case"], root/stage["folder"]
        observation = try_read(dest/"observation.json")
        problems = incidents(dest)
        failures.extend(dict(case=key, **z) for z in problems)
        event_rows = []
        for n, mode, ms, ids, sec in specs(key):
            d = dest/"data"/n
            if not d.exists():
                continue
            t = try_read(d/"result.json")
            e = rows(d)
            event_rows.extend(e)
            trial = dict(case=key, trial=n, stage_status=stage["status"],
                         **{k:t.get(k,"") for k in TRIAL_KEYS})
            trial.update(mode=mode, buffer_ms=ms, drained=len(e), expected=len(ids))
            for k in ("worker_syscr","worker_rchar","system_steal_ticks","cpu_percent","read_bytes"):
                trial["play_"+k] = t.get("play",{}).get(k,"")
            trial["prepare_cpu_ns"] = t.get("prepare",{}).get("cpu_ns","")
            trial["first_prepare_ns"] = t.get("first_prepare_ns","")
            trials.append(trial)
        nbad = max(len(problems),sum(e[8] for e in event_rows))
        bad = str(nbad) if nbad or event_rows else "—"
        minimum = f"{min(e[7] for e in event_rows)/1e6:.3f}" if event_rows else "—"
        delay = f"{observation['max_late_ns']/1e6:.3f}" if observation.get("timer") else "—"
        table.append(f"| {CASES[key][1]} | {stage['status']} | {progress(dest,key)} | {bad} | {minimum} | {delay} |")
        if stage.get("why"):
            reasons.append(f"- {key}　{stage['why']}")
    not_run = [c for c in state["plan"] if not any(s["case"] == c for s in state["stages"])]
    for key in not_run:
        table.append(f"| {CASES[key][1]} | 未実施 | — | — | — | — |")
    name = "AudioOS　手元試験の結果"
    lines = [f"# {name}", "", f"**{state['course']}　{state['status']}**　開始 {state['start_utc']}　終了 {state.get('end_utc','未記録')}", "",
             f"Linux {env['kernel']}　{env['architecture']}　仮想環境 {env['virtualization']}　時計観測 {'有効' if state['monitor'] else 'なし'}", "",
             "| 試験 | 判定 | 完了曲数 | 枯渇 | 最小残量 ms | 独立タイマー最大遅れ ms |",
             "| --- | --- | ---: | ---: | ---: | ---: |", *table, "",
             "合格の範囲は完了した各行に限る。短時間の結果は8時間判定に加算しない。500 msは別条件。"
             "未完了行は残った記録の範囲だけを表示。独立タイマーは監視プロセス側の値で、音切れ時間とは異なる。", ""]
    v5 = {s["case"]:s["status"] for s in state["stages"]}
    if "v5" in v5:
        combined = "PASS" if v5["v5"] == v5.get("switch") == "PASS" else "未成立"
        lines += [f"この実行でのV5標準80 msの切替と8時間の両条件　**{combined}**。個別実行時は別の切替記録も確認する。", ""]
    if reasons:
        lines += ["## 要確認", "", *reasons, ""]
    if state.get("error"):
        lines += [state["error"], ""]
    lines += ["## バッファ枯渇の切り分け", ""]
    if failures:
        lines.extend(["| 試験 | 曲・フレーム | 段階 | 供給 µs | 待機 ms | 枯渇 ms | 独立タイマーとの重なり ms |",
                      "| --- | --- | --- | ---: | ---: | ---: | ---: |"])
        for z in failures[:50]:
            match = f"{z['overlap_ns']/1e6:.3f}" if "overlap_ns" in z else "未確認"
            lines.append(f"| {z['case']} {z['trial']} | {z['track']}・{z['frame']} | {z['stage']} | "
                         f"{z['service_ns']/1000:.2f} | {z['wait_ns']/1e6:.3f} | {z['late_ns']/1e6:.3f} | {match} |")
        lines += ["", "全件は incidents.json に保存。device-wait はPCM照合後の出力待ち、before-transfer は転送入口より前、"
                  "compare は照合中。独立タイマーの遅れと重なる場合は共通の実行遅延も疑う。重なりの有無だけで原因は断定できない。", ""]
    else:
        lines += ["保存済みのHostログには枯渇の詳細行がない。未完了やログ欠落がある場合は判定を保留する。", ""]
    lines += ["## 記録の読み方", "", "trials.csv は各試行の指標。時間は列名の ns、s に従う。"
              "play_worker_syscr は再生中のワーカー読み込み回数。空欄は未測定。events.txt は曲ごとの出力記録。"
              "CPU steal はOS全体の集計。PCMは仮想出力で照合し、USB DACの実出力はこの結果に含めない。",""]
    (root/"report.md").write_text("\n".join(lines), encoding="utf-8")
    save(root/"incidents.json",failures)
    with (root/"trials.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(trials[0]) if trials else ["case","trial","result"])
        writer.writeheader()
        writer.writerows(trials)


def archive(root):
    """Only include known generated evidence. Waveforms, executables and environment strings are excluded."""
    target = root.with_suffix(".zip")
    files = ["report.md","session.json","incidents.json","trials.csv","build.json","build-v7.json"]
    selected = [root/p for p in files if (root/p).is_file()]
    for path in sorted(root.glob("[0-9][0-9]-*")):
        for n in ("runner.log","timer.csv","observation.json","data/summary.json","data/report.md"):
            if (path/n).is_file():
                selected.append(path/n)
        for d in sorted((path/"data").glob("[0-9]*")):
            if not d.is_dir() or d.is_symlink():
                continue
            for n in ("events.txt","times.bin","phases.jsonl","progress.json","result.json","host.log","memory.json","writes.csv"):
                if (d/n).is_file():
                    selected.append(d/n)
    temp = target.with_suffix(".zip.part")
    checks = []
    with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED, compresslevel=4) as z:
        for p in selected:
            if p.is_symlink() or root.resolve() not in p.resolve().parents:
                continue
            n = p.relative_to(root).as_posix()
            data = p.read_bytes()
            if p.name == "runner.log":
                data = data.replace(str(root.parent.parent).encode(), b"[TEST_DIR]")
            checks.append(f"{hashlib.sha256(data).hexdigest()}  {n}\n")
            z.writestr(n, data)
        z.writestr("SHA256SUMS","".join(checks))
    with zipfile.ZipFile(temp) as z:
        if z.testzip():
            raise RuntimeError("結果ZIPの検証に失敗")
    temp.replace(target)
    return target
