"""Outside the audio path. Sample at queue boundaries, not at every PCM block."""
from pathlib import Path
import time


def interrupts(text, soft=False):
    """Numeric IRQ lines exclude e.g. local timers and IPIs. CPU IDs may be sparse."""
    lines = text.splitlines()
    if not lines or not lines[0].split():
        raise ValueError("no interrupt counters")
    ids = [int(s.removeprefix("CPU")) for s in lines[0].split() if s.startswith("CPU")]
    if len(set(ids)) != len(lines[0].split()):
        raise ValueError("bad interrupt header")
    rows = {}
    for line in lines[1:]:
        name, _, raw = line.partition(":")
        name = name.strip()
        if not name.isdecimal() and not soft:
            continue
        fields = raw.split()
        counts = list(map(int, fields[:len(ids)]))
        if not name or len(counts) != len(ids) or name in rows:
            raise ValueError("incomplete interrupt row")
        rows[name] = (fields[len(ids):], dict(zip(ids, counts)))
    if not rows:
        raise ValueError("no interrupt rows")
    return rows


def scheduler(tid):
    root = Path(f"/proc/{tid}")
    result = {}
    for filename, keys in [("sched", {"se.nr_migrations": "migrations"}),
                           ("status", {"voluntary_ctxt_switches": "voluntary",
                                       "nonvoluntary_ctxt_switches": "involuntary"})]:
        try:
            for line in (root/filename).read_text().splitlines():
                key, _, value = line.partition(":")
                if key.strip() in keys:
                    result[keys[key.strip()]] = int(value)
        except (ValueError, OSError):
            continue
    return result


def snapshot(tid):
    sample = {"worker": scheduler(tid), "ns": time.monotonic_ns()}
    for name in ("interrupts", "softirqs"):
        try:
            sample[name] = interrupts((Path("/proc")/name).read_text(), name == "softirqs")
        except (ValueError, OSError) as exc:
            sample[name] = str(exc)
    return sample


def cpu_delta(before, after):
    if isinstance(before, str) or isinstance(after, str):
        # The recorded read error stands in for the counters.
        raise ValueError(before if isinstance(before, str) else after)  # noqa: TRY004
    if before.keys() != after.keys():
        raise ValueError("interrupt rows changed")
    totals = {}
    for key, (label, counts) in before.items():
        end_label, end = after[key]
        if label != end_label or counts.keys() != end.keys():
            raise ValueError("interrupt identity or CPUs changed")
        for cpu, initial in counts.items():
            if end[cpu] < initial:
                raise ValueError("regressing counter")
            totals[str(cpu)] = totals.get(str(cpu), 0) + end[cpu]-initial
    return totals


def delta(before, after):
    missing = {}
    result = dict(elapsed_ns=after["ns"]-before["ns"], unavailable=missing)
    for name in ("migrations", "voluntary", "involuntary"):
        a, b = before["worker"].get(name), after["worker"].get(name)
        if a is None or b is None or b < a:
            missing[name] = "missing or regressing worker counter"
        else:
            result[name] = b-a
    for name in ("interrupts", "softirqs"):
        try:
            result[name] = cpu_delta(before[name], after[name])
        except ValueError as exc:
            missing[name] = str(exc)
    return result
