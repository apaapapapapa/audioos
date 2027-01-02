"""V5: measure real time on the standalone, packaged Host without opening a DAC."""

import argparse
import array
import hashlib
import json
import os
import platform
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
import wave
from datetime import datetime, timezone
from pathlib import Path

BUILD = Path(__file__).resolve().parents[2] / "target/v5"
HOST = BUILD / "host/usr/bin/audioos-host"
ALSA = BUILD / "alsa/libasound_module_pcm_audioosv5.so"
FORMATS = [(44100, 16), (48000, 16), (96000, 24), (192000, 24)]
NS = 1_000_000_000
ROW = struct.Struct("=5I")
API = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def write_json(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")
    tmp.replace(path)


def program(case):
    cycle = [1, 2, 3, 4]
    if case == "switch":
        # 50 triples each contain two same-format reopens, then change rate once.
        ids = [k for i in range(50) for k in (1 + i % 4, 5 + i % 4, 1 + i % 4)]
        return ids + [3], 1
    if case == "endurance":
        return cycle * 60, 120
    if case in ("compare", "compare-buffer"):
        return cycle * 15, 30
    check(case == "smoke", "unknown case")
    return cycle, 1


def fmt(key):
    return FORMATS[(key - 1) % len(FORMATS)]


def fixture(path, key, seconds):
    rate, bits = fmt(key)
    with wave.open(str(path), "wb") as f:
        f.setparams((2, bits // 8, rate, 0, "NONE", ""))
        for second in range(seconds):
            first = key * 32_000_000 + rate * second
            counters = array.array("I", range(first, first + rate))
            if sys.byteorder == "big":
                counters.byteswap()
            raw = counters.tobytes()
            if bits == 24:
                block = bytearray(6 * rate)
                for i in range(4):
                    block[i::6] = raw[i::4]
                block[4::6] = b"\xa5" * rate
                block[5::6] = b"\x5a" * rate
                raw = bytes(block)
            f.writeframesraw(raw)


def prepare(root, ids, seconds):
    root.mkdir(parents=True)
    (root / "alsa.conf").write_text(
        "pcm.hw { @args [ CARD DEV ] @args.CARD { type string } @args.DEV { type integer } type audioosv5 }\n"
    )
    files = []
    for key in range(1, max(ids) + 1):
        path = root / f"{key}.wav"
        fixture(path, key, seconds)
        files.append(path)
    (root / "plan").write_bytes(b"".join(ROW.pack(i, key, *fmt(key), seconds) for i, key in enumerate(ids, 1)))
    return files


def request(queue=None):
    url = "http://127.0.0.1:8787/api/"
    if queue is None:
        req = urllib.request.Request(url + "status")
    else:
        req = urllib.request.Request(
            url + "queue", json.dumps(queue).encode(), {"Content-Type": "application/json"}, method="PUT"
        )
    with API.open(req, timeout=3) as res:
        state = json.load(res)
    check(state["mode"] == "standalone" and state["failed"] is False, f"Host error: {state}")
    return state


def configure(host, pinned):
    for _ in range(100):
        check(host.poll() is None, "Host exited during startup")
        try:
            status = request()
            break
        except urllib.error.URLError:
            time.sleep(0.05)
    else:
        raise RuntimeError("Host startup timed out")
    check(status["playing"] is False, "Host not idle")
    tasks = Path(f"/proc/{host.pid}/task")
    workers = [int(t.name) for t in tasks.iterdir() if (t / "comm").read_text().strip() == "playback"]
    check(len(workers) == 1, "expected one playback thread")
    tid = workers[0]
    available = sorted(os.sched_getaffinity(tid))
    cpus = available[:1] if pinned else available
    if pinned:
        check(len(available) > 1, "cannot compare placement on one eligible CPU")
        os.sched_setaffinity(tid, cpus)
    check(sorted(os.sched_getaffinity(tid)) == cpus, "unexpected CPU set")
    return tid, available, cpus


def cpu_ticks(pid):
    # /proc/<pid>/stat: utime and stime for all Host threads, fields 14 and 15.
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return int(fields[11]) + int(fields[12])


def memory(pid):
    lines = Path(f"/proc/{pid}/status").read_text().splitlines()
    rss = {line.split(":")[0]: int(line.split()[1]) for line in lines if line.startswith(("VmRSS:", "VmHWM:"))}
    check(rss["VmHWM"] >= rss["VmRSS"] > 0, "missing RSS readings")
    return rss["VmRSS"], rss["VmHWM"]


def evaluate(events, samples, ids, seconds, begin, end, wall, buffer_ms=80):
    rows = [list(map(int, line.split())) for line in events.splitlines()]
    check(len(rows) == len(ids), "missing or extra ALSA drain")
    duration = len(ids) * seconds * NS
    check(duration <= end - begin <= duration + 30 * NS, "invalid monotonic duration")
    check(duration <= wall <= duration + 30 * NS, "invalid wall duration")
    previous = begin
    frames = shortages = reopens = timing_count = 0
    gaps = []
    for i, row in enumerate(rows):
        seq, key, rate, bits, count, start, done, margin, empty, late, n, actual_ms = row
        check(actual_ms == buffer_ms and buffer_ms in (80, 500), f"track {i + 1} buffer size")
        check((seq, key, rate, bits) == (i + 1, ids[i], *fmt(ids[i])), f"track {i + 1} order or format")
        check(count == rate * seconds, f"track {seq} frame count")
        check(previous <= start and start + seconds * NS <= done <= end, f"track {seq} clock")
        check(n == 50 * seconds - 1, f"track {seq} sample count")
        check(0 <= margin <= (buffer_ms - 20) * 1_000_000 and empty >= 0 and late >= 0, "invalid buffer measurement")
        check((margin == 0) == (empty > 0) and (empty or not late), "inconsistent buffer log")
        if i:
            reopens += rate == rows[i - 1][2]
            gaps.append(start - previous)
        frames += count
        shortages += empty
        timing_count += n
        previous = done
    check(len(samples) == timing_count and timing_count, "missing or extra service measurements")
    ordered = sorted(samples)
    return {
        "frames": frames,
        "tracks": len(rows),
        "same_format_reopens": reopens,
        "rate_changes": len(rows) - 1 - reopens,
        "shortages": shortages,
        "min_buffer_ns": min(r[7] for r in rows),
        "max_starvation_ns": max(r[9] for r in rows),
        "max_reopen_gap_ns": max(gaps, default=0),
        "samples": timing_count,
        "service_p999_ns": ordered[(999 * timing_count - 1) // 1000],
        "service_max_ns": ordered[-1],
        "monotonic_s": (end - begin) / NS,
        "wall_s": wall / NS,
        "pcm_mismatches": 0,
        "unexpected_stops": 0,
    }


def steal_ticks():
    # Linux CPU time unavailable to the entire VM. Not attributed to the Host.
    return int(Path("/proc/stat").read_text().splitlines()[0].split()[8])


def observe(host, out, ids, seconds, pinned, plan, fail_fast, buffer_ms):
    tid, available, cpus = configure(host, pinned)
    total = len(ids) * seconds
    queue = {"index": 0, "tracks": [{"id": k, "durationMs": seconds * 1000} for k in ids]}
    meta = {
        "buffer_ms": buffer_ms,
        "machine": platform.machine(),
        "kernel": platform.release(),
        "host_sha256": hashlib.sha256(HOST.read_bytes()).hexdigest(),
        "plugin_sha256": hashlib.sha256(ALSA.read_bytes()).hexdigest(),
        "placement": "pinned" if pinned else "default",
        "allowed": available,
        "worker": cpus,
        "expected_s": total,
        "started_utc": datetime.now(timezone.utc).isoformat(),
    }
    rss, _ = memory(host.pid)
    initial_ticks = cpu_ticks(host.pid)
    steal = steal_ticks()
    wall_start, begin = time.time_ns(), time.monotonic_ns()
    state = request(queue)
    check(state["playing"] is True and state["trackId"] == ids[0], "queue did not start")
    next_log = 0
    while state["playing"]:
        elapsed = (time.monotonic_ns() - begin) / NS
        check(elapsed <= total + 30, "Host timeout")
        check(host.poll() is None, "unexpected Host exit")
        if elapsed >= next_log or fail_fast:
            data = (out / "events.txt").read_text()
            rows = data[: data.rfind("\n") + 1].splitlines()
            if fail_fast and any(int(row.split()[8]) for row in rows):
                raise RuntimeError(
                    f"buffer exhausted within {len(rows)} completed tracks, "
                    f"{elapsed:.3f} s elapsed; incomplete, see events.txt and host.log"
                )
        if elapsed >= next_log:
            progress = dict(
                meta,
                elapsed_s=round(elapsed, 3),
                complete_tracks=len(rows),
                track_id=state["trackId"],
                track_ms=state["elapsedMs"],
                shortages=sum(int(row.split()[8]) for row in rows),
                completed_frames=sum(int(row.split()[4]) for row in rows),
            )
            write_json(out / "progress.json", progress)
            if not next_log or elapsed >= 300 and next_log % 300 == 0:
                print(
                    "V5 running",
                    out.name,
                    progress["elapsed_s"],
                    "/",
                    total,
                    "seconds,",
                    len(rows),
                    "tracks drained",
                    flush=True,
                )
            next_log += 60
        time.sleep(0.05 if total - elapsed < 1 else 1)
        state = request()
    end, wall_end = time.monotonic_ns(), time.time_ns()
    ticks = cpu_ticks(host.pid) - initial_ticks
    final_rss, peak = memory(host.pid)
    check(host.poll() is None and sorted(os.sched_getaffinity(tid)) == cpus, "worker lost or moved")
    check(
        state["playing"] is False
        and state["trackId"] == ids[-1]
        and state["elapsedMs"] == state["durationMs"] == seconds * 1000,
        "unexpected stop",
    )
    check(os.lseek(plan.fileno(), 0, os.SEEK_CUR) == len(ids) * ROW.size, "incomplete plan")
    samples = array.array("Q")
    samples.frombytes((out / "times.bin").read_bytes())
    metrics = evaluate(
        (out / "events.txt").read_text(), samples, ids, seconds, begin, end, wall_end - wall_start, buffer_ms
    )
    meta.update(
        metrics,
        cpu_percent=round(100 * ticks / os.sysconf("SC_CLK_TCK") / metrics["monotonic_s"], 5),
        cpu_ticks=ticks,
        vm_steal_ticks=steal_ticks() - steal,
        ticks_per_s=os.sysconf("SC_CLK_TCK"),
        initial_rss_kib=rss,
        final_rss_kib=final_rss,
        peak_rss_kib=peak,
        result="FAIL" if metrics["shortages"] else "PASS",
    )
    return meta


def trial(root, out, files, ids, seconds, pinned=False, fail_fast=False, buffer_ms=80):
    out.mkdir()
    # Refuse to send PUT to another Host already using this port.
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", 8787))
    with (
        (root / "plan").open("rb") as plan,
        (out / "events.txt").open("xb") as events,
        (out / "times.bin").open("xb") as times,
        (out / "host.log").open("xb") as log,
    ):
        fds = dict(V5_PLAN=plan.fileno(), V5_EVENTS=events.fileno(), V5_TIMES=times.fileno())
        env = {k: v for k, v in os.environ.items() if not k.startswith(("AUDIOOS_", "ALSA_"))}
        env.update({k: str(v) for k, v in fds.items()})
        env.update(
            ALSA_PLUGIN_DIR=str(ALSA.parent),
            ALSA_CONFIG_PATH=str(root / "alsa.conf"),
            AUDIOOS_MODE="standalone",
            AUDIOOS_DEVICE="hw:V5,0",
        )
        if buffer_ms != 80:
            env["AUDIOOS_ALSA_BUFFER_MS"] = str(buffer_ms)
        with subprocess.Popen(
            [HOST, *files], env=env, pass_fds=tuple(fds.values()), stdout=log, stderr=subprocess.STDOUT
        ) as host:
            try:
                report = observe(host, out, ids, seconds, pinned, plan, fail_fast, buffer_ms)
            except Exception as error:
                write_json(out / "result.json", {"result": "FAIL", "error": str(error)})
                raise
            finally:
                host.terminate()
                try:
                    host.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    host.kill()
    write_json(out / "result.json", report)
    print("V5 result", out.name, json.dumps(report, sort_keys=True), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=["smoke", "switch", "endurance", "compare", "compare-buffer"])
    parser.add_argument(
        "--buffer-ms",
        type=int,
        choices=[80, 500],
        default=80,
        help="Host ALSA queue; default uses the unmodified 80 ms setting",
    )
    parser.add_argument("--out", type=Path, help="new evidence directory")
    parser.add_argument(
        "--stop-on-underrun", action="store_true", help="fail endurance after the first affected track drains"
    )
    args = parser.parse_args()
    if args.case == "compare-buffer" and args.buffer_ms != 80:
        parser.error("compare-buffer uses a fixed 80 vs 500 ms pair")
    if args.stop_on_underrun and args.case != "endurance":
        parser.error("--stop-on-underrun only applies to endurance")
    check(HOST.is_file() and ALSA.is_file(), "run bash scripts/v5/build.sh first")
    ids, seconds = program(args.case)
    root = (args.out or BUILD / (args.case + "-" + str(time.time_ns()))).resolve()
    print("V5", args.case, root, flush=True)
    files = prepare(root, ids, seconds)
    order = ["AB", "BA", "AB"] if args.case in ("compare", "compare-buffer") else ["A"]
    trials = []
    for i, pair in enumerate(order, 1):
        for arm in pair:
            pin = args.case == "compare" and arm == "B"
            size = 500 if args.case == "compare-buffer" and arm == "B" else args.buffer_ms
            item = trial(
                root,
                root / f"{i}{arm}",
                files,
                ids,
                seconds,
                pinned=pin,
                fail_fast=args.stop_on_underrun,
                buffer_ms=size,
            )
            trials.append(item)
            for field in ("allowed", "host_sha256", "plugin_sha256"):
                check(item[field] == trials[0][field], f"{field} changed across runs")
    passed = all(r["result"] == "PASS" for r in trials)
    write_json(
        root / "summary.json",
        {"case": args.case, "order": order, "trials": trials, "result": "PASS" if passed else "FAIL"},
    )
    check(passed, "buffer exhaustion detected")


if __name__ == "__main__":
    main()
