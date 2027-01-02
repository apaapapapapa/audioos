"""Linux counters taken by an external observer, never inside the PCM loop."""

import ctypes
import time
from pathlib import Path


def values(path, *names):
    rows = dict(line.split(":", 1) for line in path.read_text().splitlines() if ":" in line)
    return {k: int(rows[k].split()[0]) for k in names}


def network(lines):
    # /proc/<pid>/net/dev is the entire network namespace, not PID accounting.
    devices = {}
    for line in lines[2:]:
        name, row = line.strip().rsplit(":", 1)
        fields = row.split()
        devices[name] = (int(fields[0]), int(fields[8]))
    if "lo" not in devices:
        raise RuntimeError("missing loopback counters")
    return devices


def system():
    lines = Path("/proc/stat").read_text().splitlines()
    totals = {line.split()[0]: int(line.split()[1]) for line in lines if line.startswith(("intr ", "softirq "))}
    return dict(
        system_irq=totals["intr"], system_softirq=totals["softirq"], system_steal_ticks=int(lines[0].split()[8])
    )


class Meter:
    def __init__(self, pid, tid):
        self.root = Path(f"/proc/{pid}")
        self.worker = self.root / "task" / str(tid)
        self.tasks = set((self.root / "task").iterdir())
        self.devices = None
        # A process CPU clock covers all threads and resolves short preparations.
        clock = ctypes.c_int()
        error = ctypes.CDLL(None).clock_getcpuclockid(pid, ctypes.byref(clock))
        if error:
            raise OSError(error, "process CPU clock unavailable")
        self.clock = clock.value

    def stamp(self):
        return time.monotonic_ns(), time.clock_gettime_ns(self.clock)

    def read(self):
        counts = values(self.root / "io", "read_bytes", "write_bytes", "rchar", "wchar", "syscr", "syscw")
        worker = values(self.worker / "io", "rchar", "syscr")
        counts.update(worker_rchar=worker["rchar"], worker_syscr=worker["syscr"])
        counts.update(system())
        devices = network((self.root / "net/dev").read_text().splitlines())
        if self.devices is not None and self.devices != set(devices):
            raise RuntimeError("network interfaces changed")
        self.devices = set(devices)
        counts.update(
            lo_rx=devices["lo"][0],
            lo_tx=devices["lo"][1],
            other_rx=sum(rx for k, (rx, _) in devices.items() if k != "lo"),
            other_tx=sum(tx for k, (_, tx) in devices.items() if k != "lo"),
        )
        if set((self.root / "task").iterdir()) != self.tasks:
            raise RuntimeError("Host thread set changed")
        counts.update(voluntary=0, involuntary=0)
        for task in self.tasks:
            cs = values(task / "status", "voluntary_ctxt_switches", "nonvoluntary_ctxt_switches")
            counts["voluntary"] += cs["voluntary_ctxt_switches"]
            counts["involuntary"] += cs["nonvoluntary_ctxt_switches"]
        rss = values(self.root / "status", "VmRSS", "VmHWM")
        if not 0 < rss["VmRSS"] <= rss["VmHWM"]:
            raise RuntimeError("invalid RSS")
        return counts, rss["VmRSS"], rss["VmHWM"]


def interval(before, after, start, finish):
    counts = {k: n - before[0][k] for k, n in after[0].items()}
    counts.update(elapsed_ns=finish[0] - start[0], cpu_ns=finish[1] - start[1])
    if min(counts.values()) < 0 or not counts["elapsed_ns"]:
        raise RuntimeError("invalid time or regressing counter")
    return counts


def summarize(rows):
    if not rows:
        raise RuntimeError("missing phase samples")
    sums = {k: sum(r["counts"][k] for r in rows) for k in rows[0]["counts"]}
    return dict(
        **sums,
        measurements=len(rows),
        peak_sampled_rss_kib=max(r["rss_kib"] for r in rows),
        cpu_percent=round(100 * sums["cpu_ns"] / sums["elapsed_ns"], 6),
        observer_ns=sum(r["observer_ns"] for r in rows),
    )


def report_table(case, trials):
    """One row per Host, retaining trial order and the two measurement phases."""
    lines = [
        f"# AudioOS V7　{case}",
        "",
        (
            f"単体 Host、80 ms。1 試行は {trials[0]['expected_s']} 秒分の PCM。"
            "各行は実行順。準備には曲の切替と先読みを含む。CPU は 1 コアを 100% とする。"
        ),
        "",
        "| # | 方式 | PCM フレーム | 枯渇 | 初回準備 ms | 最大 RSS KiB | p99.9 µs | 最大 µs | 最小残量 ms |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for i, r in enumerate(trials, 1):
        lines.append(
            f"| {i} | {r['mode']} | {r['frames']} | {r['shortages']} | "
            f"{r['first_prepare_ns'] / 1e6:.3f} | {r['peak_rss_kib']} | "
            f"{r['service_p999_ns'] / 1e3:.2f} | {r['service_max_ns'] / 1e3:.2f} | "
            f"{r['min_buffer_ns'] / 1e6:.2f} |"
        )
    for phase, title in (("prepare", "準備"), ("play", "再生")):
        lines += [
            "",
            f"## {title}区間の合計",
            "",
            (
                "| # | 方式 | 経過 ms | CPU ms | CPU % | 再生スレッドの読取 B | 読取回数 | "
                "Host ディスク読／書 B | lo 受／送 B | 他 受／送 B | IRQ／softirq | 自発／非自発切替 |"
            ),
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for i, r in enumerate(trials, 1):
            p = r[phase]
            lines.append(
                f"| {i} | {r['mode']} | {p['elapsed_ns'] / 1e6:.3f} | {p['cpu_ns'] / 1e6:.3f} | "
                f"{p['cpu_percent']:.5f} | {p['worker_rchar']} | {p['worker_syscr']} | "
                f"{p['read_bytes']} / {p['write_bytes']} | {p['lo_rx']} / {p['lo_tx']} | "
                f"{p['other_rx']} / {p['other_tx']} | {p['system_irq']} / {p['system_softirq']} | "
                f"{p['voluntary']} / {p['involuntary']} |"
            )
    lines += [
        "",
        (
            "読取は論理 I/O。ディスクは Linux が Host に計上した量で、ログ書き込みを含む。"
            "lo は制御用の通信を含む。通信量はネットワーク名前空間、割り込みは OS 全体の値。"
            "仮想出力での特性であり、実機や音質の判定には使わない。"
        ),
        "",
    ]
    return "\n".join(lines)
