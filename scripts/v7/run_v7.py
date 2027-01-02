"""Measure the three AudioOS sources on one Linux Host with clocked virtual ALSA."""

import argparse
import array
import hashlib
import http.client
import json
import os
import platform
import socket
import struct
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from metrics import Meter, interval, summarize, report_table

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/v5"))
import run as v5
from run import check, write_json

BUILD = ROOT / "target/v7"
HOST = BUILD / "host/usr/bin/audioos-host"
PLUGIN = BUILD / "alsa/libasound_module_pcm_audioosv5.so"
MODES = ("streaming", "track", "album")
MARK = struct.Struct("=4Q")
BUFFER = 80


def program(case, mode=None):
    if case == "endurance":
        check(mode is None or mode in MODES, "invalid source")
        return *v5.program("endurance"), [(mode,) if mode else ("album", "track", "streaming")]
    check(mode is None, "--mode only applies to endurance")
    if case == "smoke":
        return *v5.program("smoke"), [MODES]
    check(case in ("pilot", "compare"), "invalid case")
    # Rotate first, middle and last positions on the same machine.
    order = [MODES[i:] + MODES[:i] for i in range(3)]
    ids, seconds = v5.program("compare") if case == "compare" else ([1, 2, 3, 4], 3)
    return ids, seconds, order


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for data in iter(lambda: f.read(1024 * 1024), b""):
            h.update(data)
    return h.hexdigest()


def kit():
    path = ROOT / "build-v7.json"
    if not path.exists():
        return None
    build = json.loads(path.read_text())
    check(build["machine"] == platform.machine(), "wrong kit architecture")
    for p in (HOST, PLUGIN, Path(__file__), Path(__file__).with_name("metrics.py"), Path(v5.__file__)):
        check(digest(p) == build["sha256"][str(p.resolve().relative_to(ROOT))], f"file changed: {p}")
    HOST.chmod(HOST.stat().st_mode | 0o100)
    return build


def observe(host, sock, plan, out, files, mode, ids, seconds):
    tid, allowed, _ = v5.configure(host, False)
    sizes = {i: path.stat().st_size - 44 for i, path in enumerate(files, 1)}
    meta = dict(
        mode=mode,
        buffer_ms=BUFFER,
        allowed=allowed,
        kernel=platform.release(),
        machine=platform.machine(),
        started_utc=datetime.now(timezone.utc).isoformat(),
        host_sha256=digest(HOST),
        plugin_sha256=digest(PLUGIN),
        expected_s=len(ids) * seconds,
        ticks_per_s=os.sysconf("SC_CLK_TCK"),
    )
    queue = {"index": 0, "tracks": [{"id": k, "durationMs": seconds * 1000} for k in ids]}
    meter = Meter(host.pid, tid)
    rows = []
    control = http.client.HTTPConnection("127.0.0.1", 8787, timeout=5)
    with closing(control), (out / "phases.jsonl").open("x") as log, (out / "events.txt").open() as events:
        prev = meter.read()
        meta["initial_rss_kib"] = prev[1]
        wall = time.time_ns()
        start = meter.stamp()
        begin = start[0]
        # The streaming PUT cannot return until the observer releases the open marker.
        control.request("PUT", "/api/queue", json.dumps(queue), {"Content-Type": "application/json"})
        for seq, key in enumerate(ids, 1):
            for playing in (1, 0):
                sock.settimeout(30 if playing else seconds + 10)
                marker = sock.recv(MARK.size + 1)
                check(len(marker) == MARK.size, "incomplete marker")
                number, opening, mono, cpu = MARK.unpack(marker)
                check((number, opening) == (seq, playing), f"wrong marker {seq}/{playing}")
                finish = mono, cpu
                current = meter.read()
                data = interval(prev, current, start, finish)
                start = meter.stamp()
                check(start[0] >= finish[0], "inconsistent marker time")
                sock.sendall(b"+")
                prev = current
                row = dict(
                    seq=seq,
                    key=key,
                    phase="prepare" if playing else "play",
                    counts=data,
                    rss_kib=current[1],
                    observer_ns=start[0] - finish[0],
                )
                rows.append(row)
                log.write(json.dumps(row) + "\n")
                log.flush()
                if playing:
                    if seq == 1:
                        response = control.getresponse()
                        check(response.status == (200 if mode == "streaming" else 202), f"queue HTTP {response.status}")
                        state = json.load(response)
                        control.close()
                        check(
                            state["sourceMode"] == mode
                            and not state["failed"]
                            and state["loading"] == (mode != "streaming")
                            and state["playing"] == (mode == "streaming"),
                            state,
                        )
                    # One identical control query per track, never poll for the preload boundary.
                    time.sleep(0.25)
                    state = v5.request()
                    expected = {"streaming": 0, "track": sizes[key], "album": sum(sizes.values())}
                    check(
                        state["playing"]
                        and not state["loading"]
                        and state["trackId"] == key
                        and state["sourceMode"] == mode
                        and state["memoryBytes"] == expected[mode],
                        state,
                    )
                    meta["max_pcm_bytes"] = max(meta.get("max_pcm_bytes", 0), state["memoryBytes"])
                else:
                    fields = events.readline().split()
                    check(len(fields) == 12 and int(fields[0]) == seq, "missing drain record")
                    progress = dict(
                        mode=mode,
                        drained=seq,
                        tracks=len(ids),
                        elapsed_s=(finish[0] - begin) / v5.NS,
                        shortages=int(fields[8]),
                    )
                    write_json(out / "progress.json", progress)
                    if seq == 1 or seq % 10 == 0:
                        print("V7 progress", out.name, progress, flush=True)
                    if seconds == 120:
                        check(int(fields[8]) == 0, f"underrun at track {seq}, endurance failed")
                check(
                    host.poll() is None and finish[0] - begin <= (seq * seconds + 30) * v5.NS, "Host lost or timed out"
                )

    for _ in range(100):
        state = v5.request()
        if not state["loading"] and not state["playing"]:
            break
        time.sleep(0.01)
    end, elapsed = time.monotonic_ns(), time.time_ns() - wall
    check(
        not state["playing"]
        and not state["loading"]
        and not state["paused"]
        and state["memoryBytes"] == 0
        and state["trackId"] == ids[-1]
        and state["elapsedMs"] == state["durationMs"] == seconds * 1000,
        state,
    )
    check(os.lseek(plan.fileno(), 0, os.SEEK_CUR) == len(ids) * v5.ROW.size, "incomplete plan")
    check(sorted(os.sched_getaffinity(tid)) == allowed, "worker placement changed")
    samples = array.array("Q")
    samples.frombytes((out / "times.bin").read_bytes())
    metrics = v5.evaluate((out / "events.txt").read_text(), samples, ids, seconds, begin, end, elapsed, BUFFER)
    _, final, peak = meter.read()
    groups = {phase: summarize([r for r in rows if r["phase"] == phase]) for phase in ("prepare", "play")}
    meta.update(
        metrics,
        **groups,
        peak_rss_kib=peak,
        final_rss_kib=final,
        first_prepare_ns=rows[0]["counts"]["elapsed_ns"],
        result="FAIL" if metrics["shortages"] else "PASS",
    )
    return meta


def trial(inputs, out, files, mode, ids, seconds):
    out.mkdir()
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", 8787))
    parent, child = socket.socketpair(type=socket.SOCK_SEQPACKET)
    with (
        parent,
        child,
        (inputs / "plan").open("rb") as plan,
        (out / "events.txt").open("xb") as events,
        (out / "times.bin").open("xb") as times,
        (out / "host.log").open("xb") as log,
    ):
        fds = dict(V5_PLAN=plan.fileno(), V5_EVENTS=events.fileno(), V5_TIMES=times.fileno(), V7_METER=child.fileno())
        env = {k: v for k, v in os.environ.items() if not k.startswith(("AUDIOOS_", "ALSA_"))}
        env.update({k: str(v) for k, v in fds.items()})
        env.update(
            ALSA_PLUGIN_DIR=str(PLUGIN.parent),
            ALSA_CONFIG_PATH=str(inputs / "alsa.conf"),
            AUDIOOS_MODE="standalone",
            AUDIOOS_DEVICE="hw:V5,0",
            AUDIOOS_SOURCE_MODE=mode,
            AUDIOOS_ALSA_BUFFER_MS=str(BUFFER),
        )
        with subprocess.Popen(
            [HOST, *files], env=env, pass_fds=tuple(fds.values()), stdout=log, stderr=subprocess.STDOUT
        ) as host:
            child.close()
            try:
                result = observe(host, parent, plan, out, files, mode, ids, seconds)
            finally:
                host.terminate()
                try:
                    host.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    host.kill()
    return result


def validate(case, order, trials):
    modes = [mode for group in order for mode in group]
    check(modes and modes == [r["mode"] for r in trials], "missing trial or out of order")
    ids, seconds, expected_order = program(case, modes[0] if case == "endurance" and len(modes) == 1 else None)
    check(order == expected_order and set(modes) <= set(MODES), "incomplete or invalid order")
    for r in trials:
        check(r["result"] == "PASS", f"{r['mode']} failed: {r.get('error', 'buffer exhaustion')}")
    for r in trials:
        for key in ("allowed", "host_sha256", "plugin_sha256", "machine", "kernel", "buffer_ms"):
            check(r[key] == trials[0][key], f"{key} changed")
        check(
            r["buffer_ms"] == BUFFER
            and r["tracks"] == len(ids)
            and r["frames"] == sum(v5.fmt(k)[0] * seconds for k in ids)
            and r["samples"] == (50 * seconds - 1) * len(ids)
            and min(r["wall_s"], r["monotonic_s"]) >= seconds * len(ids),
            "incomplete trial",
        )
        check(
            r["min_buffer_ns"] > 0 and r["shortages"] == r["pcm_mismatches"] == r["unexpected_stops"] == 0,
            "trial failed",
        )
        check(r["prepare"]["measurements"] == r["play"]["measurements"] == r["tracks"], "incomplete phase data")
        if case == "endurance":
            check(
                r["tracks"] == 240
                and r["frames"] == 2736720000
                and r["samples"] == 1439760
                and r["rate_changes"] == 239
                and min(r["wall_s"], r["monotonic_s"]) >= 28800,
                "incomplete endurance evidence",
            )


def execute(case, mode, out, build):
    ids, seconds, order = program(case, mode)
    summary = dict(
        case=case, order=order, seconds_per_track=seconds, ids=ids, build=build, trials=[], result="INCOMPLETE"
    )
    write_json(out / "summary.json", summary)
    with tempfile.TemporaryDirectory(dir=out, prefix="wav-") as tmp:
        inputs = Path(tmp) / "inputs"
        files = v5.prepare(inputs, ids, seconds)
        summary["wav_sha256"] = [digest(p) for p in files]
        for group, modes in enumerate(order, 1):
            for source in modes:
                path = out / f"{group}-{source}"
                # Read the same data immediately before each run. Do not drop global caches.
                check(summary["wav_sha256"] == [digest(p) for p in files], "fixture changed")
                try:
                    report = trial(inputs, path, files, source, ids, seconds)
                except Exception as exc:  # noqa: BLE001 # Record it and go on with the next trial.
                    report = dict(mode=source, result="FAIL", error=str(exc))
                write_json(path / "result.json", report)
                summary["trials"].append(report)
                write_json(out / "summary.json", summary)
                print("V7", case, path.name, json.dumps(report, sort_keys=True), flush=True)
    try:
        validate(case, order, summary["trials"])
    except Exception:
        summary["result"] = "FAIL"
        raise
    else:
        (out / "report.md").write_text(report_table(case, summary["trials"]), encoding="utf-8")
        summary["result"] = "PASS"
    finally:
        write_json(out / "summary.json", summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=("smoke", "pilot", "compare", "endurance"))
    parser.add_argument("--mode", choices=MODES, help="run one endurance trial instead of all three")
    parser.add_argument("--out", type=Path, help="new output directory")
    args = parser.parse_args()
    if args.mode and args.case != "endurance":
        parser.error("--mode is only valid with endurance")
    build = kit()
    check(HOST.is_file() and PLUGIN.is_file(), "run bash scripts/v7/build.sh first")
    out = (args.out or (ROOT if build else BUILD) / f"v7-{args.case}-{time.time_ns()}").resolve()
    check(not out.with_name(out.name + ".zip").exists(), "evidence ZIP already exists")
    out.mkdir(parents=True)
    print("V7", args.case, out, flush=True)
    try:
        execute(args.case, args.mode, out, build)
    finally:
        archive = out.with_name(out.name + ".zip")
        with ZipFile(archive, "x", compression=ZIP_DEFLATED, compresslevel=1) as z:
            for p in [out / "summary.json", out / "report.md", *sorted(out.glob("[1-3]-*/*"))]:
                if p.is_file() and p.suffix in {".json", ".jsonl", ".txt", ".bin", ".log", ".md"}:
                    z.write(p, p.relative_to(out))
        print("V7 evidence", archive, flush=True)
    print("V7", args.case, args.mode or "all modes", "PASS", flush=True)


if __name__ == "__main__":
    main()
