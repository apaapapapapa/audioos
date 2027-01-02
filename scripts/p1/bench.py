#!/usr/bin/env python3
"""P1 paired playback comparisons and isolation of V7 evidence writes."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
from statistics import median
import sys
import tempfile
import time
from typing import Any
from zipfile import ZipFile, ZIP_DEFLATED

from plans import PAIRS, trials
from runner import ROOT, run_trial, check, v7, write_json


def hardware():
    info: dict[str, Any] = {}
    for line in Path("/proc/cpuinfo").read_text().splitlines():
        key, _, value = line.partition(":")
        if key.strip() in ("model name", "CPU part", "CPU implementer", "model", "cpu family"):
            info.setdefault(key.strip(), value.strip())
    cpu = Path("/sys/devices/system/cpu")
    for key, path in [("smt", "smt/active"), ("governor_cpu0", "cpu0/cpufreq/scaling_governor")]:
        try:
            info[key] = (cpu / path).read_text().strip()
        except OSError:
            info[key] = None
    info["cache"] = []
    for directory in sorted(cpu.glob("cpu[0-9]*/cache/index*")):
        try:
            item = {k: (directory / k).read_text().strip() for k in ("level", "type", "size", "shared_cpu_list")}
            if item not in info["cache"]:
                info["cache"].append(item)
        except OSError:
            continue
    return info


def differences(case, results):
    check(len(results) % 2 == 0 and len(results) > 0, "missing pair")
    deltas = []
    placement_keys = []
    if case == "affinity":
        placement_keys = [
            key for key in ("migrations", "voluntary", "involuntary") if all(key in row["placement"] for row in results)
        ]
        check(all(r["allowed"] == results[0]["allowed"] for r in results), "allowed CPUs changed")
        check(len({r["pin"] for r in results if r["arm"] == "affinity"}) == 1, "worker CPU changed between pairs")
    for i in range(0, len(results), 2):
        left, right = results[i : i + 2]
        if case != "baseline" and left["arm"] not in ("long", "album"):
            left, right = right, left
        expected = {"reuse": ("long", "short"), "baseline": ("album", "album")}.get(case, ("album", case))
        check((left["arm"], right["arm"]) == expected, "different pairing")
        if case == "affinity":
            check(
                left["worker"] == left["allowed"]
                and len(left["worker"]) > 1
                and left["pin"] is None
                and right["worker"] == [right["pin"]]
                and right["pin"] in left["allowed"],
                "invalid affinity comparison",
            )
        else:
            check(left["worker"] == right["worker"], "mismatched worker")
        for key in (
            "host_sha256",
            "plugin_sha256",
            "wav_sha256",
            "allowed",
            "max_pcm_bytes",
            "keys",
            "seconds",
            "frames",
            "windows",
        ):
            check(left[key] == right[key], f"mismatched {key}")
        d = {k: right[k] - left[k] for k in ("service_p999_ns", "service_max_ns", "min_buffer_ns", "peak_rss_kib")}
        for phase in ("prepare", "play"):
            d[phase + "_cpu_ns"] = right[phase]["cpu_ns"] - left[phase]["cpu_ns"]
        check(("pmu" in left) == ("pmu" in right), "missing PMU result")
        if "pmu" in left:
            check(left["pmu"]["event"] == right["pmu"]["event"], "different events")
            d["per_million"] = right["pmu"]["median_per_million"] - left["pmu"]["median_per_million"]
        for key in placement_keys:
            d["worker_" + key] = right["placement"][key] - left["placement"][key]
        if case == "affinity":
            cpu = str(right["pin"])
            for key in ("interrupts", "softirqs"):
                if all(cpu in r["placement"].get(key, {}) for r in results):
                    d["cpu_" + key] = right["placement"][key][cpu] - left["placement"][key][cpu]
        deltas.append(d)
    return dict(
        pairs=deltas,
        median={k: median(row[k] for row in deltas) for k in deltas[0]},
        maximum_absolute={k: max(abs(row[k]) for row in deltas) for k in deltas[0]},
    )


def report(out, summary):
    rows = summary["trials"]
    lines = [
        "# AudioOS P1　" + summary["case"],
        "",
        "実行状態　" + summary["status"],
        "",
        "仮想 ALSA・80 ms。PCM と測定記録の確認。音質や実機での優劣は判定しない。",
        "",
        (
            "| 条件 | フレーム | 枯渇 | 最小残量 ms | p99.9 µs | Host 書込回数 | 再生スレッド書込回数 | "
            "ストレージ計上 B | カウンター / 100 万フレーム |"
        ),
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in rows:
        metric = r.get("pmu", {}).get("median_per_million")
        value = "未測定" if metric is None else f"{metric:.2f}"
        lines.append(
            f"| {r['arm']} | {r['frames']} | {r['shortages']} | {r['min_buffer_ns'] / 1e6:.3f} | "
            f"{r['service_p999_ns'] / 1e3:.2f} | {r['play']['syscw']} | {r['play']['worker_syscw']} | "
            f"{r['play']['write_bytes']} | {value} |"
        )
    lines += [
        "",
        "## 再生区間の書き込みの内訳",
        "",
        "| 条件 | 供給時間 B | 曲末記録 B | HTTP 応答 B | 未説明の Host 差分 B |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for r in rows:
        a = r["attribution"]
        lines.append(
            f"| {r['arm']} | {a['timing_bytes']} | {a['event_bytes']} | {a['status_bytes']} | {a['extra_host_bytes']} |"
        )
    if summary["pmu_requested"] or summary["task_clock"]:
        name = rows[0]["pmu"]["event"] if rows else "未測定"
        lines += ["", f"対象イベント　{name}。task-clock はソフトウェア時計の動作確認専用。"]
    if "io_explained" in summary:
        lines += ["", "各曲の書込回数とバイト数の差分　" + ("すべて 0" if summary["io_explained"] else "要調査")]
    if "comparison" in summary:
        lines += [
            "",
            "## 変更条件 − 基準条件（A/A は後 − 先）",
            "",
            "各組の差とその中央値。PMU は各試行内の区間中央値を使用。",
            "",
            "| 指標 | 各組 | 中央値 |",
            "| --- | --- | ---: |",
        ]
        for key, mid in summary["comparison"]["median"].items():
            pairs = ", ".join(f"{d[key]:.3f}" for d in summary["comparison"]["pairs"])
            lines.append(f"| {key} | {pairs} | {mid:.3f} |")
    if summary.get("requested_cpu") is not None:
        cpu = str(summary["requested_cpu"])
        lines += [
            "",
            "## CPU 配置",
            "",
            f"準備から終了までの差分。IRQ と softirq は CPU {cpu} 全体。欠測は未測定と表示。",
            "",
            "| 条件 | 再生 CPU | 移動 | 自発切替 | 非自発切替 | 番号付き IRQ | softirq |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for r in rows:
            stats = r["placement"]
            values = [stats.get(k, "未測定") for k in ("migrations", "voluntary", "involuntary")]
            values += [stats.get(k, {}).get(cpu, "未測定") for k in ("interrupts", "softirqs")]
            pin = "固定なし" if r["pin"] is None else cpu
            lines.append(f"| {r['arm']} | {pin} | " + " | ".join(map(str, values)) + " |")
    if summary.get("error"):
        lines.extend(["", summary["error"]])
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def execute(args, out, host, plugin, build):
    plan = trials(args.case, args.smoke, args.reverse)
    meta = dict(
        case=args.case,
        smoke=args.smoke,
        plan=plan,
        trials=[],
        status="RUNNING",
        identity=build,
        requested_cpu=args.worker_cpu,
        raw_event=args.raw_event,
        runner_sha256={p.name: v7.digest(p) for p in sorted((ROOT / "scripts/p1").glob("*.py"))},
        start_utc=datetime.now(timezone.utc).isoformat(),
        kernel=platform.release(),
        machine=platform.machine(),
        hardware=hardware(),
        build="kit" if args.kit else "source",
        pmu_requested=args.case in (*PAIRS, "probe") and not args.no_pmu and not args.smoke and not args.task_clock,
        task_clock=args.task_clock,
    )
    write_json(out / "summary.json", meta)
    try:
        for n, arm in enumerate(plan, 1):
            print(f"[{n}/{len(plan)}] {arm}", flush=True)
            trial = run_trial(out / f"{n:02}-{arm}", host, plugin, arm, args)
            meta["trials"].append(trial)
            write_json(out / "summary.json", meta)
            print(
                f"  {trial['frames']} frames, worker writes {trial['play']['worker_syscw']}, "
                f"Host writes {trial['play']['syscw']}, storage {trial['play']['write_bytes']} B",
                flush=True,
            )
        if args.case in PAIRS:
            meta["comparison"] = differences(args.case, meta["trials"])
        if args.case == "io":
            meta["io_explained"] = all(r["io_explained"] for r in meta["trials"])
        meta["status"] = "PASS"
    except (Exception, KeyboardInterrupt) as error:
        meta.update(
            status="INCOMPLETE" if isinstance(error, KeyboardInterrupt) else "FAIL", error=str(error) or "interrupted"
        )
        raise
    finally:
        meta["end_utc"] = datetime.now(timezone.utc).isoformat()
        write_json(out / "summary.json", meta)
        report(out, meta)
        archive = out.with_name(out.name + ".zip")
        with ZipFile(archive, "x", ZIP_DEFLATED) as z:
            for path in sorted(out.glob("**/*")):
                if path.is_file() and path.suffix in {".md", ".json", ".jsonl", ".txt", ".bin", ".log"}:
                    z.write(path, path.relative_to(out))
        print(meta["status"], archive, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=("io", "smoke", "probe", *PAIRS))
    parser.add_argument("--kit", action="store_true", help="original checked-in V7 kit, for io only")
    parser.add_argument("--seconds", type=int, choices=(1, 120), default=1, help="io seconds per track")
    parser.add_argument("--single", action="store_true", help="io: 44.1 kHz only")
    parser.add_argument("--quick", action="store_true", help="exercise one pair at 4 s/arm without PMU")
    parser.add_argument("--reverse", action="store_true", help="swap A/B order within each pair")
    parser.add_argument("--task-clock", action="store_true", help="probe the software clock only, no cache measurement")
    parser.add_argument("--no-pmu", action="store_true", help="only verify virtual PCM and resource use")
    parser.add_argument("--raw-event", type=lambda s: int(s, 0), help="model-specific Linux PERF_TYPE_RAW config")
    parser.add_argument("--worker-cpu", type=int, help="pin only the child playback thread")
    parser.add_argument("--out", type=Path, help="new directory outside the fixed field kit")
    args = parser.parse_args()
    args.smoke = args.case == "smoke" or args.quick
    allowed = os.sched_getaffinity(0)
    if args.case == "affinity":
        if len(allowed) < 2:
            parser.error("affinity comparison needs at least two allowed CPUs")
        if args.worker_cpu is None:
            args.worker_cpu = max(allowed)
    if args.worker_cpu is not None and args.worker_cpu not in allowed:
        parser.error("worker CPU outside allowed set")
    if args.case != "io" and (args.kit or args.single or args.seconds != 1):
        parser.error("--kit, --seconds and --single apply to io")
    if args.case not in PAIRS and (args.quick or args.reverse):
        parser.error("--quick and --reverse apply to paired experiments")
    if args.task_clock and (args.case != "probe" or args.raw_event is not None):
        parser.error("--task-clock is a separate software-only probe")
    if args.case == "probe" and args.no_pmu:
        parser.error("probe requires PMU counters")
    if args.raw_event is not None and (
        args.no_pmu or args.smoke or args.case not in (*PAIRS, "probe") or not 0 <= args.raw_event < 2**64
    ):
        parser.error("use --raw-event with a full PMU experiment and a 64-bit unsigned config")
    out = (args.out or ROOT / "target/p1" / f"{args.case}-{time.time_ns()}").resolve()
    check(not out.is_relative_to(ROOT / "scripts/v5-v7"), "do not use the running field kit for evidence")
    check(not out.with_name(out.name + ".zip").exists(), "archive already exists")
    with tempfile.TemporaryDirectory() as tmp:
        host, plugin = v7.HOST, v7.PLUGIN
        if args.kit:
            sys.path.insert(0, str(ROOT / "scripts/v5-v7"))
            import support

            build = support.unpack(Path(tmp), platform.machine())["7"]
            host = support.hostpath(Path(tmp) / "v7", 7)
            plugin = support.pluginpath(Path(tmp) / "v7", 7)
        else:
            manifest = ROOT / "target/p1/build.json"
            check(manifest.is_file(), "build the Host first: bash scripts/p1/build.sh")
            build = json.loads(manifest.read_text())
            for path in (host, plugin, ROOT / "target/p1/counters.so"):
                check(
                    v7.digest(path) == build["sha256"].get(str(path.relative_to(ROOT))),
                    "P1 binary changed, run bash scripts/p1/build.sh again",
                )
        out.mkdir(parents=True)
        execute(args, out, host, plugin, build)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError) as err:
        sys.exit(str(err))
