"""Linux-only P1 observer. The V7 sink verifies all PCM. No real device is opened."""

import array
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, closing

import placement
from plans import CONFIG, playlist

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/v7"))
import run_v7 as v7
from metrics import Meter, interval, summarize, values
from run import check, configure, evaluate, prepare, request, write_json

COUNTS = ("syscr", "rchar", "syscw", "wchar", "write_bytes")


def worker_io(pid, tid):
    return values(Path(f"/proc/{pid}/task/{tid}/io"), *COUNTS)


def get_bytes():
    # Count the entire response, including the HTTP status line and headers.
    with socket.create_connection(("127.0.0.1", 8787), timeout=4) as sock:
        sock.sendall(b"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1:8787\r\nConnection: close\r\n\r\n")
        with sock.makefile("rb") as f:
            raw = f.read(65536)
    header, sep, body = raw.partition(b"\r\n\r\n")
    check(sep and header.startswith(b"HTTP/1.1 200 "), "incomplete status response")
    return json.loads(body), len(raw)


def classify(counts, timed, event, http_bytes):
    # Compare actual bytes, not block-rounded storage accounting. Unmatched
    # bytes remain visible even if the syscall count matches by coincidence.
    return dict(
        timing_bytes=timed,
        event_bytes=event,
        status_bytes=http_bytes,
        extra_worker_bytes=counts["worker_wchar"] - timed - event,
        extra_worker_writes=counts["worker_syscw"] - 2,
        extra_host_bytes=counts["wchar"] - timed - event - http_bytes,
        extra_host_writes=counts["syscw"] - 2 - int(http_bytes > 0),
    )


def run_trial(out, host, plugin, arm, args):
    out.mkdir()
    files, queue, seconds, windows = playlist(arm, args.smoke, args.seconds if args.case == "io" else None)
    if args.case == "io" and args.single:
        files = queue = [1]
    if args.case == "probe":
        files = queue = windows = [1]
    keys = [files[i - 1] for i in queue]
    source = "track" if arm == "track" else "album"
    status_probe = arm not in ("no-status", "ram-log")
    meta = dict(
        arm=arm,
        mode=source,
        seconds=seconds,
        ids=queue,
        keys=keys,
        windows=windows,
        expected_s=seconds * len(queue),
        host_sha256=v7.digest(host),
        plugin_sha256=v7.digest(plugin),
    )
    write_json(out / "plan.json", meta)
    with ExitStack() as stack:
        use = stack.enter_context
        tmp = Path(use(tempfile.TemporaryDirectory(dir=out)))
        inputs = tmp / "inputs"
        paths = prepare(inputs, keys, seconds)
        tracks = [paths[k - 1] for k in files]
        sizes = [p.stat().st_size - 44 for p in tracks]
        meta["wav_sha256"] = [v7.digest(p) for p in paths]

        def output(name):
            if arm == "ram-log":
                return use(os.fdopen(os.memfd_create(name), "w+b"))
            return use((out / name).open("x+b"))

        events, times = output("events.txt"), output("times.bin")
        plan = use((inputs / "plan").open("rb"))
        log = use((out / "host.log").open("xb"))
        phases = use((out / "phases.jsonl").open("x"))
        observer, child = socket.socketpair(type=socket.SOCK_SEQPACKET)
        use(observer)
        use(child)
        fds = dict(V5_PLAN=plan.fileno(), V5_TIMES=times.fileno(), V5_EVENTS=events.fileno(), V7_METER=child.fileno())
        env = {k: v for k, v in os.environ.items() if not k.startswith(("AUDIOOS_", "ALSA_", "LD_PRELOAD"))}
        env.update({k: str(v) for k, v in fds.items()})
        env.update(
            ALSA_CONFIG_PATH=str(inputs / "alsa.conf"),
            ALSA_PLUGIN_DIR=str(plugin.parent),
            AUDIOOS_MODE="standalone",
            AUDIOOS_DEVICE="hw:V5,0",
            AUDIOOS_SOURCE_MODE=source,
            AUDIOOS_ALSA_BUFFER_MS="80",
        )
        if arm in CONFIG:
            env[CONFIG[arm]] = "1"
        pin = args.worker_cpu if args.case != "affinity" or arm == "affinity" else None
        # The immutable kit predates the Host option. Keep its external pinning.
        if pin is not None and not args.kit:
            env["AUDIOOS_WORKER_CPU"] = str(pin)
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", 8787))
        proc = use(
            subprocess.Popen(
                [host, *tracks], env=env, pass_fds=tuple(fds.values()), stdout=log, stderr=subprocess.STDOUT
            )
        )
        stack.callback(proc.kill)
        child.close()
        tid, initial, _ = configure(proc, False)
        allowed = sorted(os.sched_getaffinity(proc.pid))
        if pin is not None and args.kit:
            check(pin in initial, "worker CPU outside allowed set")
            os.sched_setaffinity(tid, {pin})
        worker = sorted(os.sched_getaffinity(tid))
        check(allowed == sorted(os.sched_getaffinity(0)), "Host main CPU set changed")
        check(worker == (allowed if pin is None else [pin]), "worker CPU set differs from plan")
        meta.update(allowed=allowed, worker=worker, tid=tid, pin=pin)
        meter = Meter(proc.pid, tid)
        counters = None
        samples = []
        if windows and not args.no_pmu:
            from counters import Counters

            counters = use(Counters(tid, args.raw_event, args.task_clock))
            meta["counters"] = counters.info
            write_json(out / "counters.json", counters.info)
        rows = []
        placement_start = placement.snapshot(tid) if args.worker_cpu is not None else None
        begin = meter.stamp()
        wall = time.time_ns()
        before = meter.read()
        initial_rss = before[1]
        prior_io = worker_io(proc.pid, tid)
        previous = begin
        accepted = request({"index": 0, "tracks": [{"id": i, "durationMs": seconds * 1000} for i in queue]})
        check(accepted["loading"] and accepted["sourceMode"] == source, "preload not accepted")
        if not args.kit:
            for flag, name in [("purePlayback", "pure"), ("prefetch", "prefetch"), ("lockPcm", "lock")]:
                check(accepted.get(flag) == (arm == name), f"Host does not confirm {flag}, rebuild the Host")
        peak_pcm = 0
        seen_events = seen_times = 0
        for seq, track in enumerate(queue, 1):
            response_bytes = 0
            for opening in (1, 0):
                observer.settimeout(30 if opening else seconds + 10)
                marker = observer.recv(v7.MARK.size + 1)
                check(len(marker) == v7.MARK.size, f"lost marker {seq}, see host.log")
                index, kind, mono, cpu = v7.MARK.unpack(marker)
                check((index, kind) == (seq, opening), "wrong output order")
                current = meter.read()
                now_io = worker_io(proc.pid, tid)
                counts = interval(before, current, previous, (mono, cpu))
                counts.update({"worker_" + k: now_io[k] - prior_io[k] for k in COUNTS})
                check(min(counts.values()) >= 0, "regressing worker I/O counter")
                row = dict(
                    seq=seq,
                    track=track,
                    key=keys[seq - 1],
                    phase="prepare" if opening else "play",
                    counts=counts,
                    rss_kib=current[1],
                    marker_ns=mono,
                )
                if not opening:
                    size_e, size_t = os.fstat(events.fileno()).st_size, os.fstat(times.fileno()).st_size
                    row["attribution"] = classify(counts, size_t - seen_times, size_e - seen_events, response_bytes)
                    seen_events, seen_times = size_e, size_t
                previous = meter.stamp()
                observer.sendall(b"+")
                row["observer_ns"] = previous[0] - mono
                before, prior_io = current, now_io
                rows.append(row)
                phases.write(json.dumps(row) + "\n")
                phases.flush()
                if opening:
                    if status_probe:
                        time.sleep(0.25)
                        state, response_bytes = get_bytes()
                        expected = sizes[track - 1] if source == "track" else sum(sizes)
                        check(
                            state["playing"] and state["trackId"] == track and state["memoryBytes"] == expected,
                            f"incorrect queue or cache at {seq}",
                        )
                        peak_pcm = max(peak_pcm, expected)
                    if counters and seq in windows:
                        samples.append(counters.window(seq, mono))
                else:
                    length = row["attribution"]["event_bytes"]
                    line = os.pread(events.fileno(), length, size_e - length)
                    check(len(line.split()) == 12 and int(line.split()[8]) == 0, f"underrun at {seq}")
                    if seq % 10 == 0:
                        print(f"  {arm} {seq}/{len(queue)}", flush=True)
        for _ in range(100):
            state = request()
            if not state["playing"] and not state["loading"]:
                break
            time.sleep(0.01)
        end, wall = time.monotonic_ns(), time.time_ns() - wall
        check(
            not any(state[k] for k in ("playing", "loading", "paused", "failed", "memoryBytes"))
            and state["trackId"] == queue[-1]
            and state["elapsedMs"] == seconds * 1000,
            "invalid terminal state",
        )
        check(sorted(os.sched_getaffinity(tid)) == meta["worker"], "worker CPU set changed")
        check(sorted(os.sched_getaffinity(proc.pid)) == allowed, "Host main CPU set changed")
        if placement_start is not None:
            meta["placement"] = placement.delta(placement_start, placement.snapshot(tid))
        check(plan.tell() == len(keys) * v7.v5.ROW.size, "incomplete plan")
        if arm == "pure":
            with closing(http.client.HTTPConnection("127.0.0.1", 8787, timeout=4)) as conn:
                conn.request("GET", "/api/pure")
                report = json.load(conn.getresponse())
                write_json(out / "pure.json", report)
                check(report["outcome"] == "complete" and report["dropped"] == 0, "pure evidence missing")
        peak = meter.read()[2]
        proc.terminate()
        proc.wait(timeout=3)
        payload = os.pread(times.fileno(), seen_times, 0)
        raw = os.pread(events.fileno(), seen_events, 0)
        if arm == "ram-log":
            (out / "events.txt").write_bytes(raw)
            (out / "times.bin").write_bytes(payload)
        service = array.array("Q")
        service.frombytes(payload)
        metrics = evaluate(raw.decode(), service, keys, seconds, begin[0], end, wall, 80)
        if arm == "pure":
            check(report["frames"] == metrics["frames"], "Pure frame count differs")
        if counters:
            from counters import finalize

            meta["pmu"] = finalize(samples, raw, windows, out)
        for phase in ("prepare", "play"):
            meta[phase] = summarize([r for r in rows if r["phase"] == phase])
        meta["io_explained"] = not any(
            value
            for row in rows
            if row["phase"] == "play"
            for key, value in row["attribution"].items()
            if key.startswith("extra_")
        )
        meta["attribution"] = {
            k: sum(r["attribution"][k] for r in rows if r["phase"] == "play") for k in rows[-1]["attribution"]
        }
        check(meta["play"]["worker_syscr"] == meta["play"]["worker_rchar"] == 0, "file read in RAM playback")
        meta.update(
            metrics,
            initial_rss_kib=initial_rss,
            peak_rss_kib=peak,
            max_pcm_bytes=peak_pcm if status_probe else None,
            terminal=state,
            result="PASS",
        )
        write_json(out / "result.json", meta)
        return meta
