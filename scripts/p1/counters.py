"""External PMU observer. No counter reads in the playback worker."""

import ctypes
import os
from pathlib import Path
from statistics import median
import struct
import time
from typing import Any

from run import check, write_json, NS

# Linux perf_event.h type,config. Generic events are not model-specific LLC reads.
EVENTS = {
    "cycles": (0, 0),
    "instructions": (0, 1),
    "cache-references": (0, 2),
    "cache-misses": (0, 3),
    "page-faults": (1, 2),
    "context-switches": (1, 3),
    "cpu-migrations": (1, 4),
}
RATIO = 0.90


class Counters:
    def __init__(self, tid, raw_event, task_clock=False):
        lib = Path(__file__).resolve().parents[2] / "target/p1/counters.so"
        open_event = ctypes.CDLL(str(lib), use_errno=True).open_counter
        open_event.argtypes = (ctypes.c_int, ctypes.c_uint, ctypes.c_uint64)
        open_event.restype = ctypes.c_int
        self.fds = {}
        events = EVENTS.copy()
        if raw_event is not None:
            # Keep this group small on machines with few programmable counters.
            events = {"raw": (4, raw_event), "cycles": (0, 0), "instructions": (0, 1)}
        self.primary = "raw" if raw_event is not None else "cache-misses"
        if task_clock:
            self.primary = "task-clock"
            events = {"task-clock": (1, 1)}
        self.info: dict[str, Any] = dict(
            events=events, user_only=True, min_running=RATIO, unavailable={}, primary=self.primary
        )
        try:
            for name, (kind, config) in events.items():
                fd = open_event(tid, kind, config)
                if fd == -1:
                    self.info["unavailable"][name] = os.strerror(ctypes.get_errno())
                else:
                    self.fds[name] = fd
            check(
                self.primary in self.fds,
                f"PMU unavailable: {self.info['unavailable']}. Use --no-pmu only for a PCM/timing run.",
            )
        except BaseException:
            self.close()
            raise

    def close(self):
        for fd in self.fds.values():
            os.close(fd)
        self.fds.clear()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def snapshot(self, deadline):
        time.sleep(max(0, deadline - time.monotonic_ns()) / NS)
        result = {}
        for name, fd in self.fds.items():
            start = time.monotonic_ns()
            triple = os.read(fd, 24)
            finish = time.monotonic_ns()
            check(len(triple) == 24 and finish - start <= 5_000_000, "incomplete or delayed PMU read")
            result[name] = [(start + finish) // 2, *struct.unpack("=QQQ", triple)]
        return result

    def window(self, seq, opened):
        return dict(
            seq=seq, primary=self.primary, before=self.snapshot(opened + 2 * NS), after=self.snapshot(opened + 12 * NS)
        )


def normalize(sample, event):
    seq, _, rate, _, count, start, end, _, shortages, *_ = event
    check(seq == sample["seq"] and shortages == 0, "mismatched or stalled PMU window")
    normalized = {}
    for name, (t0, v0, e0, r0) in sample["before"].items():
        t1, v1, e1, r1 = sample["after"][name]
        check(
            start <= t0 < t1 <= end and abs(t0 - start - 2 * NS) <= NS // 10 and abs(t1 - t0 - 10 * NS) <= NS // 10,
            "counter window crosses a boundary or is misaligned",
        )
        # Exact consumed frame indices on the verified virtual clock. These are
        # not submission positions: ALSA may already hold up to 80 ms more.
        first, last = ((t - start) * rate // NS for t in (t0, t1))
        check(0 <= first < last <= count, "window exceeds track")
        enabled, running = e1 - e0, r1 - r0
        check(v1 >= v0 and 0 <= running <= enabled, "invalid counter delta")
        fraction = running / enabled if enabled else 0
        scaled = (v1 - v0) * enabled / running if fraction >= RATIO else None
        normalized[name] = dict(
            first=first,
            frames=last - first,
            count=v1 - v0,
            enabled_ns=enabled,
            running_ns=running,
            running_fraction=fraction,
            per_million=scaled * 1e6 / (last - first) if scaled is not None else None,
        )
    return normalized


def finalize(samples, raw, windows, out):
    check([s["seq"] for s in samples] == windows and windows, "missing PMU windows")
    events = [list(map(int, line.split())) for line in raw.splitlines()]
    for sample in samples:
        sample["counters"] = normalize(sample, events[sample["seq"] - 1])
    write_json(out / "windows.json", samples)
    primary = samples[0]["primary"]
    values = [s["counters"][primary]["per_million"] for s in samples]
    check(all(v is not None for v in values), "primary counter unavailable or running fraction below 90%")
    return dict(event=primary, windows=len(samples), median_per_million=median(values))
