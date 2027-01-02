"""Exercise packaged binaries with private ALSA file sinks, never a real sound card."""

import fcntl
import http.client
import json
import os
import resource
import select
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import wave
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path

# Keep the 32-bit regression separate from the four V1 formats.
FORMATS = [(44100, 16), (48000, 16), (96000, 24), (192000, 24), (192000, 32)]
FRAMES = 32771  # A partial last block at every rate, under 2**16 unique frames.


def environment(settings):
    return {k: v for k, v in os.environ.items() if not k.startswith("AUDIOOS_")} | settings


@contextmanager
def service(*args, pass_fds=(), **settings):
    with subprocess.Popen(
        args, stdout=subprocess.PIPE, env=environment(settings), pass_fds=pass_fds, text=True
    ) as proc:
        try:
            assert proc.stdout
            assert select.select([proc.stdout], [], [], 5)[0], "startup timed out"
            line = proc.stdout.readline()
            assert "AudioOS" in line, f"failed to start {args[0]}"
            print(line.strip())
            yield proc
        finally:
            proc.terminate()


def api(path, method="GET", body=None, expected=200):
    request = urllib.request.Request(
        "http://127.0.0.1:8787/api/" + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            assert response.status == expected
            if path == "events":
                return json.loads(response.readline().decode().removeprefix("data: "))
            return json.load(response)
    except urllib.error.HTTPError as error:
        assert error.code == expected, error


def queue(track):
    return {"index": 0, "tracks": [{"id": track, "durationMs": 1}]}


def fixtures(root):
    paths, pcm, tracks = [], [], []
    for i, (rate, bits) in enumerate(FORMATS, 1):
        path = root / f"{rate}-{bits}.wav"
        width = bits // 8
        mask = (1 << bits) - 1
        # A full-width counter and its complement identify channel, track and position.
        data = bytearray()
        for frame in range(FRAMES):
            left = (frame * 0x1020305 + i) & mask
            data.extend(left.to_bytes(width, "little"))
            data.extend((mask ^ left).to_bytes(width, "little"))
        with wave.open(str(path), "wb") as f:
            f.setparams((2, width, rate, 0, "NONE", ""))
            f.writeframes(data)
        paths.append(path)
        pcm.append(data)
        tracks.append({"id": i, "title": path.stem, "durationMs": (FRAMES * 1000 + rate - 1) // rate})
    return paths, pcm, tracks


def wait_idle():
    deadline = time.monotonic() + 5
    while True:
        state = api("status")
        if not state["playing"] and not state["loading"]:
            assert state["memoryBytes"] == 0, state
            return state
        assert time.monotonic() < deadline, "playback did not finish"
        time.sleep(0.01)


def wait_stopped(track):
    state = wait_idle()
    assert state["trackId"] == track["id"] and not state["failed"], state
    assert state["elapsedMs"] == track["durationMs"], state


def read_pipe(pipe, *, pace=False):
    data = bytearray()
    while True:
        assert select.select([pipe], [], [], 5)[0], "ALSA did not close capture"
        if pace:
            # Even on a single CPU, give the HTTP handler time to enqueue pause.
            time.sleep(0.005)
        chunk = pipe.read(65536)
        if not chunk:
            return data
        data.extend(chunk)


def start(track, source):
    state = api("queue", "PUT", queue(track["id"]), 200 if source == "streaming" else 202)
    assert state["sourceMode"] == source and state["trackId"] == track["id"], state
    assert state["durationMs"] == track["durationMs"], state
    assert state["loading"] == (source != "streaming") and state["playing"] != state["loading"]
    assert not state["failed"] and state["elapsedMs"] == 0
    return state


def check_resume(capture, track, expected, path, source):
    """Backpressure the actual ALSA writer until pause has been submitted."""
    os.mkfifo(capture)
    with os.fdopen(os.open(capture, os.O_RDONLY | os.O_NONBLOCK), "rb", buffering=0) as pipe:
        fcntl.fcntl(pipe, fcntl.F_SETPIPE_SZ, 4096)
        start(track, source)
        assert select.select([pipe], [], [], 5)[0], "no PCM before pause"
        control = http.client.HTTPConnection("127.0.0.1", 8787, timeout=5)
        try:
            control.request("POST", "/api/command", '"pause"', {"Content-Type": "application/json"})
            # The worker drains accepted frames before replying. Read them to unblock it.
            first = read_pipe(pipe, pace=True)
            paused = json.load(control.getresponse())
        finally:
            control.close()
        assert not paused["playing"] and not paused["failed"], paused
        assert paused["trackId"] == track["id"] and 0 < paused["elapsedMs"] < track["durationMs"], paused
        assert 0 < len(first) < len(expected)
        assert paused["paused"] and not paused["loading"]
        assert paused["memoryBytes"] == (0 if source == "streaming" else len(expected))
        api("source", "PUT", "streaming", 409)
        # Truncate the original inode. A still-open file or a name-only cache cannot pass.
        if source != "streaming":
            saved = path.read_bytes()
            path.write_bytes(b"")
        assert api("command", "POST", "play")["playing"]
        rest = read_pipe(pipe)
        wait_stopped(track)
        if source != "streaming":
            path.write_bytes(saved)
        assert first + rest == expected, f"pause/resume PCM mismatch: {track}"
    capture.unlink()


def compare(mode, paths, pcm, tracks, captures, source):
    info = api("events")
    assert info["mode"] == mode and info["tracks"] == tracks, info
    if source == "streaming":
        assert info["sourceMode"] == source, info
    else:
        assert api("source", "PUT", source)["sourceMode"] == source
    assert api("events")["sourceMode"] == source
    api("queue", "PUT", queue(42), 422)
    for track, data, (rate, bits) in zip(tracks, pcm, FORMATS, strict=True):
        # ALSA expands these fields using the negotiated parameters, not the WAV header.
        encoding = {16: "S16_LE", 24: "S24_3LE", 32: "S32_LE"}[bits]
        capture = captures / f"{rate}-{encoding}-2.raw"
        start(track, source)
        wait_stopped(track)
        assert capture.read_bytes() == data, f"PCM mismatch: {track}"
        capture.unlink()
        assert api("command", "POST", "stop")["elapsedMs"] == 0
        check_resume(capture, track, data, paths[track["id"] - 1], source)
        print(
            f"{mode} {source} id={track['id']} {track['title']}: ALSA captured identical PCM, "
            f"pause/resume: all frames preserved ({FRAMES}, {encoding})"
        )


def sources(mode, paths, pcm, tracks, captures):
    for source in ("streaming", "track", "album"):
        compare(mode, paths, pcm, tracks, captures, source)


def check_album(host, output, paths, pcm, tracks, captures):
    # Queue order differs from the library. Start mid-queue, with a duplicate ID.
    order = [4, 0, 2, 1, 3, 4]
    items = [queue(i + 1)["tracks"][0] for i in order]
    request = {"tracks": items, "index": 1}
    capture = captures / "44100-S16_LE-2.raw"
    os.mkfifo(capture)
    with (
        service(host, *paths, **output, AUDIOOS_SOURCE_MODE="album", AUDIOOS_GAPLESS="1", AUDIOOS_MEMORY_MIB="1"),
        os.fdopen(os.open(capture, os.O_RDONLY | os.O_NONBLOCK), "rb", buffering=0) as pipe,
    ):
        fcntl.fcntl(pipe, fcntl.F_SETPIPE_SZ, 4096)
        api("source", "PUT", "other", 422)
        assert sum(map(len, pcm)) < 2**20 < sum(len(pcm[i]) for i in order)
        assert api("queue", "PUT", request, 202)["loading"]
        assert select.select([pipe], [], [], 5)[0], "missing PCM"
        state = api("status")
        assert state["playing"] and state["memoryBytes"] == sum(map(len, pcm)), state
        assert state["memoryLimitBytes"] == 2**20
        for path in paths:
            path.write_bytes(b"")
        assert read_pipe(pipe) == pcm[0]
        wait_stopped(tracks[4])
        capture.unlink()
        for i, filename in enumerate(("48000-S16_LE", "96000-S24_3LE", "192000-S24_3LE", "192000-S32_LE"), 1):
            dest = captures / (filename + "-2.raw")
            assert dest.read_bytes() == pcm[i]
            dest.unlink()
        # A fresh run must revalidate the files and never fall back.
        assert api("command", "POST", "play", 202)["loading"]
        assert wait_idle()["failed"] and not any(captures.iterdir())
    fixtures(paths[0].parent)
    with service(host, *paths, **output, AUDIOOS_SOURCE_MODE="album"):
        # A missing last item must prevent even the first frame from being played.
        paths[-1].unlink()
        api("queue", "PUT", request, 202)
        assert wait_idle()["failed"] and not any(captures.iterdir())
        assert api("source", "PUT", "track")["sourceMode"] == "track"
        api("queue", "PUT", {"tracks": [items[1], items[-1]], "index": 0}, 202)
        failed = wait_idle()
        assert failed["failed"] and failed["trackId"] == 5, failed
        assert capture.read_bytes() == pcm[0]
        capture.unlink()
    fixtures(paths[0].parent)
    print("V6: mixed album, deduplication, source truncation, failure boundaries and release passed")


def check_limits(root, host, output, captures):
    path = root / "sized.wav"
    with wave.open(str(path), "wb") as f:
        f.setparams((2, 2, 48000, 0, "NONE", ""))
        f.writeframes(bytes(2**20))
    over = root / "over.wav"
    with wave.open(str(over), "wb") as f:
        f.setparams((2, 2, 48000, 0, "NONE", ""))
        f.writeframes(bytes(2**20 + 4))
    with service(host, path, over, path, **output, AUDIOOS_MEMORY_MIB="1"):
        api("source", "PUT", "album")
        pair = {"tracks": [queue(i)["tracks"][0] for i in (1, 3)], "index": 0}
        api("queue", "PUT", pair, 413)
        assert not any(captures.iterdir()) and api("status")["trackId"] is None
        api("queue", "PUT", queue(1), 202)
        assert not wait_idle()["failed"]
        capture = captures / "48000-S16_LE-2.raw"
        assert capture.stat().st_size == 2**20
        capture.unlink()
        api("source", "PUT", "track")
        api("queue", "PUT", queue(2), 413)
        assert not any(captures.iterdir()) and api("status")["trackId"] == 1
        api("queue", "PUT", pair, 202)
        assert not wait_idle()["failed"]
        capture.unlink()
        api("source", "PUT", "streaming")
        api("queue", "PUT", queue(2))
        assert not wait_idle()["failed"] and capture.stat().st_size == 2**20 + 4
        capture.unlink()
    print("V6: PCM capacity, per-track vs aggregate, HTTP 413 and streaming bypass passed")


def album(*ids):
    return {"index": 0, "tracks": [{"id": i, "durationMs": 1} for i in ids]}


def write_wav(path, rate, data):
    with wave.open(str(path), "wb") as f:
        f.setparams((2, 2, rate, 0, "NONE", ""))
        f.writeframes(data)
    return path


@contextmanager
def blocked_sink(captures, rate):
    # Let the real ALSA file plugin fill a small FIFO before issuing the command.
    capture = captures / f"{rate}-S16_LE-2.raw"
    os.mkfifo(capture)
    try:
        with os.fdopen(os.open(capture, os.O_RDONLY | os.O_NONBLOCK), "rb", buffering=0) as pipe:
            fcntl.fcntl(pipe, fcntl.F_SETPIPE_SZ, 4096)
            yield pipe
    finally:
        capture.unlink()


def interrupt_output(pipe, command):
    control = http.client.HTTPConnection("127.0.0.1", 8787, timeout=5)
    try:
        replace = isinstance(command, dict)
        control.request(
            "PUT" if replace else "POST",
            "/api/queue" if replace else "/api/command",
            json.dumps(command),
            {"Content-Type": "application/json"},
        )
        # Release backpressure until the previous output closes.
        pcm = read_pipe(pipe, pace=True)
        response = control.getresponse()
        assert pcm and response.status == (202 if replace else 200), response.status
        return json.load(response), pcm
    finally:
        control.close()


def check_swaps(root, host, output, captures, evidence):
    sizes = [524288, 524288, 524288, 262144]
    paths = [
        write_wav(root / f"swap-{i}.wav", 48000 if i < 2 else 44100, bytes([i + 1]) * n) for i, n in enumerate(sizes)
    ]
    albums = [(album(1, 2), 48000, sum(sizes[:2])), (album(3, 4), 44100, sum(sizes[2:]))]

    def playing(pipe, queue, size):
        assert select.select([pipe], [], [], 5)[0], "ALSA stalled before first write"
        state = api("status")
        assert state["playing"] and state["trackId"] == queue["tracks"][0]["id"], state
        assert state["memoryBytes"] == size and state["memoryLimitBytes"] == 2**20, state

    samples = []
    with service(
        host, *paths, **output, AUDIOOS_SOURCE_MODE="album", AUDIOOS_GAPLESS="1", AUDIOOS_MEMORY_MIB="1"
    ) as proc:
        base = Path(f"/proc/{proc.pid}")
        baseline = len(list((base / "fd").iterdir()))
        for cycle in range(1, 101):
            (a, rate_a, size_a), (b, rate_b, size_b) = albums
            with blocked_sink(captures, rate_a) as first, blocked_sink(captures, rate_b) as second:
                api("queue", "PUT", a, 202)
                playing(first, a, size_a)
                loaded, _ = interrupt_output(first, b)
                assert loaded["loading"] and loaded["memoryBytes"] == 0, loaded
                playing(second, b, size_b)
                stop, _ = interrupt_output(second, "stop")
                assert not any(stop[k] for k in ("loading", "playing", "paused", "failed", "memoryBytes")), stop
            # The HTTP connection may still be closing when the reply arrives.
            deadline = time.monotonic() + 1
            while (fds := len(list((base / "fd").iterdir()))) > baseline and time.monotonic() < deadline:
                time.sleep(0.005)
            rss = next(
                int(line.split()[1]) for line in (base / "status").read_text().splitlines() if line.startswith("VmRSS:")
            )
            record = dict(
                cycle=cycle,
                from_id=a["tracks"][0]["id"],
                to_id=b["tracks"][0]["id"],
                loaded_bytes=size_b,
                released_memory_bytes=stop["memoryBytes"],
                rss_kib=rss,
                fds=fds,
            )
            print(json.dumps(record), file=evidence, flush=True)
            samples.append(rss)
            assert fds == baseline, record
            albums.reverse()
        # An oversized replacement must leave both the previous queue and its RAM intact.
        with blocked_sink(captures, 48000) as pipe:
            api("queue", "PUT", album(1, 2), 202)
            playing(pipe, album(1, 2), 2**20)
            paused, first = interrupt_output(pipe, "pause")
            assert paused["paused"] and paused["memoryBytes"] == 2**20, paused
            api("queue", "PUT", album(3, 4, 1), 413)
            assert api("status") == paused
            assert api("command", "POST", "play")["playing"]
            assert first + read_pipe(pipe) == paths[0].read_bytes()[44:] + paths[1].read_bytes()[44:]
            wait_stopped({"id": 2, "durationMs": (sizes[1] * 1000 + 191999) // 192000})
        paths[-1].unlink()
        api("queue", "PUT", album(3, 4), 202)
        assert wait_idle()["failed"] and not any(captures.iterdir())
    print(
        f"P0: 100 live album swaps and releases, stable descriptor count {baseline}, "
        f"RSS KiB first/min/max/last {samples[0]}/{min(samples)}/{max(samples)}/{samples[-1]}"
    )


def check_gapless(root, plugins, host, host_only, target, evidence):
    # Exactly 100 joins. Include adjacent cuts one frame apart and partial
    # 20 ms blocks after prefill. One WAV and its pieces use the same counter.
    signal = b"".join(struct.pack("<I", 32000000 + i) for i in range(96000))
    edges = [0, 4800] + [4801 + i * 893 for i in range(99)] + [96000]
    whole = write_wav(root / "whole.wav", 48000, signal)
    pieces = [write_wav(root / f"part-{a}.wav", 48000, signal[a * 4 : b * 4]) for a, b in pairwise(edges)]
    changed = write_wav(root / "changed.wav", 44100, signal[: 44100 * 4])
    paths = [whole, *pieces, changed]
    assert len(pieces) == 101
    config = root / "clock.conf"
    config.write_text(
        "pcm.hw { @args [ CARD DEV ] @args.CARD { type string } @args.DEV { type integer } type audioosv5 }\n"
    )
    options = dict(AUDIOOS_SOURCE_MODE="album", AUDIOOS_GAPLESS="1")
    remote = dict(AUDIOOS_MODE="host-only", AUDIOOS_TARGET_ADDR="127.0.0.1:8788")
    for mode in ("standalone", "host-only"):
        with tempfile.TemporaryFile() as plan, tempfile.TemporaryFile() as events, tempfile.TemporaryFile() as times:
            # Only three opens allowed: reference, split signal, different rate.
            for seq, rate, seconds in [(1, 48000, 2), (2, 48000, 2), (3, 44100, 1)]:
                plan.write(struct.pack("=5I", seq, 1, rate, 16, seconds))
            plan.seek(0)
            fds = dict(V5_PLAN=plan.fileno(), V5_EVENTS=events.fileno(), V5_TIMES=times.fileno())
            clock = dict(
                ALSA_CONFIG_PATH=str(config),
                ALSA_PLUGIN_DIR=str(plugins),
                AUDIOOS_DEVICE="hw:V5,0",
                pass_fds=tuple(fds.values()),
                **{k: str(v) for k, v in fds.items()},
            )

            def play():
                api("queue", "PUT", album(1), 202)
                wait_stopped({"id": 1, "durationMs": 2000})
                api("queue", "PUT", album(*range(2, len(paths) + 1)), 202)
                wait_stopped({"id": len(paths), "durationMs": 1000})

            if mode == "standalone":
                with service(host, *paths, **options, **clock):
                    play()
            else:
                with service(target, **clock), service(host_only, *paths, **remote, **options):
                    play()
            events.seek(0)
            rows = [list(map(int, line.split())) for line in events]
            assert len(rows) == 3 and not plan.read(), rows
            for i, (row, frames, seconds) in enumerate(zip(rows, [96000, 96000, 44100], [2, 2, 1]), 1):
                assert row[:5] == [i, 1, frames // seconds, 16, frames], row
                assert row[6] - row[5] >= seconds * 10**9 and row[7] > 0, row
                assert row[8:10] == [0, 0] and row[11] == 80, row
            assert rows[0][10] == 99 and rows[1][10] > 99 and rows[2][10] == 49
            assert times.tell() == 8 * sum(r[10] for r in rows)
            reopen = rows[2][5] - rows[1][6]
            assert reopen >= 0
            record = dict(mode=mode, boundaries=100, frames=96000, shortages=0, rate_change_ns=reopen, events=rows)
            print(json.dumps(record), file=evidence, flush=True)
            print(
                f"P0: {mode}, reference and 101 pieces identical, 100 joins, "
                f"0 underruns, 48→44.1 kHz reopen {reopen / 1e6:.3f} ms"
            )

    # Hold the last PCM ACK of a one-frame track, then reject it. No frame
    # or status of the next track should have been sent, and all RAM must go.
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(5)
        remote["AUDIOOS_TARGET_ADDR"] = "127.0.0.1:" + str(server.getsockname()[1])
        with service(host_only, pieces[1], whole, **remote, **options):
            api("queue", "PUT", album(1, 2), 202)
            conn, _ = server.accept()
            with conn, conn.makefile("rb", buffering=8) as reader:
                # A length and its payload can arrive in different TCP packets.
                conn.settimeout(5)
                assert reader.read(10) == struct.pack("!4sIH", b"AOS1", 48000, 16)
                conn.sendall(b"\1")
                assert reader.read(6) == b"\0\1" + signal[4800 * 4 : 4801 * 4]
                state = api("status")
                assert state["playing"] and state["trackId"] == 1 and state["elapsedMs"] == 0, state
                assert not select.select([conn], [], [], 0.03)[0]
                conn.sendall(b"\0")
                failed = wait_idle()
                assert failed["failed"] and failed["trackId"] == 1, failed
                assert not reader.read(1)


def check_profiles(root, host, host_only, output, paths, pcm, tracks, captures, remote):
    # The control is standalone album-only. Reject conflicting experiments before binding a port.
    settings = dict(AUDIOOS_SOURCE_MODE="album", AUDIOOS_PURE_PLAYBACK="1")
    for binary, opts in [
        (host, output | {"AUDIOOS_WORKER_CPU": "4294967296"}),
        (host_only, remote | {"AUDIOOS_WORKER_CPU": "-1"}),
        (host_only, remote | settings),
        (host, output | {"AUDIOOS_PURE_PLAYBACK": "1"}),
        (host, output | settings | {"AUDIOOS_PREFETCH": "1"}),
        (host, output | {"AUDIOOS_LOCK_PCM": "auto"}),
    ]:
        result = subprocess.run([binary, paths[0]], env=environment(opts), capture_output=True, timeout=4, check=False)
        assert result.returncode != 0 and b"AudioOS Host" not in result.stdout
    with service(host, *paths, **output, AUDIOOS_GAPLESS="1", AUDIOOS_MEMORY_MIB="1"):
        assert api("pure") is None and not api("status")["purePlayback"]
        api("pure", "PUT", True, 409)
        api("source", "PUT", "album")
        assert api("pure", "PUT", True)["purePlayback"]
        assert api("events")["purePlayback"]
        api("source", "PUT", "track", 409)
        # Keep the FIFO blocked until the request is enqueued. Commands are
        # serviced between writes, so do not wait synchronously for pause.
        with blocked_sink(captures, 44100) as pipe:
            api("queue", "PUT", album(1, 1), 202)
            assert select.select([pipe], [], [], 5)[0]
            paused, first = interrupt_output(pipe, "pause")
            assert paused["paused"] and paused["memoryBytes"] == len(pcm[0])
            api("pure", "PUT", False, 409)
            saved = paths[0].read_bytes()
            paths[0].write_bytes(b"")
            assert api("command", "POST", "play")["playing"]
            assert first + read_pipe(pipe) == pcm[0] * 2
            wait_stopped(tracks[0])
            paths[0].write_bytes(saved)
        report = api("pure")
        assert report["outcome"] == "complete" and report["frames"] == 2 * FRAMES and not report["dropped"]
        assert [e["state"] for e in report["events"]] == [
            "loading",
            "playing",
            "paused",
            "playing",
            "playing",
            "complete",
        ]
        with blocked_sink(captures, 44100) as pipe:
            api("queue", "PUT", album(1), 202)
            assert select.select([pipe], [], [], 5)[0]
            stopped, _ = interrupt_output(pipe, "stop")
            assert stopped["memoryBytes"] == 0 and api("pure")["outcome"] == "stopped"
        paths[1].unlink()
        api("queue", "PUT", album(1, 2), 202)
        assert wait_idle()["failed"] and api("pure")["outcome"] == "failed"
        assert not api("pure", "PUT", False)["purePlayback"]
        assert api("source", "PUT", "track")["sourceMode"] == "track"
    fixtures(root)
    with service(host, *paths, **output, AUDIOOS_SOURCE_MODE="album", AUDIOOS_PREFETCH="1"):
        assert api("status")["prefetch"]
        api("pure", "PUT", True, 409)
        compare("standalone", paths, pcm, tracks, captures, "album")
    # Validate a smaller-than-block tail and release of page locks on stop.
    if resource.getrlimit(resource.RLIMIT_MEMLOCK)[0] >= 512 * 1024:
        with service(host, paths[0], **output, **settings, AUDIOOS_LOCK_PCM="1") as proc:

            def pinned():
                return int(Path(f"/proc/{proc.pid}/status").read_text().split("VmLck:")[1].split()[0])

            baseline = pinned()
            with blocked_sink(captures, 44100) as pipe:
                api("queue", "PUT", album(1), 202)
                assert select.select([pipe], [], [], 5)[0]
                assert api("status")["lockPcm"] and pinned() > baseline
                interrupt_output(pipe, "stop")
                assert pinned() == baseline
            resource.prlimit(proc.pid, resource.RLIMIT_MEMLOCK, (0, 0))
            api("queue", "PUT", album(1), 202)
            assert wait_idle()["failed"] and not any(captures.iterdir())
    print("P1: Pure lifecycle, cached resume, gapless, source errors, independent hints and lock handling passed")


def expect_failure(label, captures):
    api("queue", "PUT", queue(1), 502)
    stopped = api("status")
    assert stopped["failed"] and not stopped["playing"], stopped
    assert not any(captures.iterdir()), label
    print(f"{label}: HTTP 502, stopped without playback")


def run(root, host, target, host_only, plugins):
    captures = root / "captures"
    captures.mkdir()
    config = root / "alsa.conf"
    config.write_text(f'''
pcm.TEST {{ type null }}
pcm.hw {{
    @args [ CARD DEV ]
    @args.CARD {{ type string }}
    @args.DEV {{ type integer }}
    type file
    slave.pcm $CARD
    file "{captures}/%r-%f-%c.raw"
    format "raw"
}}
pcm.default "hw:TEST,0"
pcm.null "hw:TEST,0"
''')
    output = dict(ALSA_CONFIG_PATH=str(config), AUDIOOS_DEVICE="hw:TEST,0")
    missing = output | {"AUDIOOS_DEVICE": "hw:MISSING,0"}
    remote = dict(AUDIOOS_MODE="host-only", AUDIOOS_TARGET_ADDR="127.0.0.1:8788", ALSA_CONFIG_PATH=str(config))
    paths, pcm, tracks = fixtures(root)

    invalid = root / "unsupported.wav"
    with wave.open(str(invalid), "wb") as f:
        f.setparams((2, 1, 48000, 0, "NONE", ""))
        f.writeframes(bytes(128))
    for settings in (output, remote):
        rejected = subprocess.run(
            [host, invalid], env=environment(settings), timeout=5, capture_output=True, text=True, check=False
        )
        assert rejected.returncode != 0 and "expected stereo PCM WAV" in rejected.stderr
        assert not any(captures.iterdir())
    print("unsupported 8-bit input rejected at startup in both modes")

    with service(host, *paths, **output):
        sources("standalone", paths, pcm, tracks, captures)

    check_album(host, output, paths, pcm, tracks, captures)
    check_limits(root, host, output, captures)

    evidence = Path("target/p0")
    evidence.mkdir(parents=True, exist_ok=True)
    with (evidence / "swaps.jsonl").open("w") as log:
        check_swaps(root, host, output, captures, log)
    with (evidence / "gapless.jsonl").open("w") as log:
        check_gapless(root, plugins, host, host_only, target, log)

    check_profiles(root, host, host_only, output, paths, pcm, tracks, captures, remote)
    playlist = root / "playlist.txt"
    playlist.write_text("\n".join(p.name for p in paths))
    with service(target, **output):
        # A malformed connection must not take down the receiver.
        with socket.create_connection(("127.0.0.1", 8788), timeout=3) as sock:
            sock.sendall(b"AOS1" + bytes(6))
            assert not sock.recv(1)
        assert not any(captures.iterdir())
        with service(host, AUDIOOS_PLAYLIST=str(playlist), **remote):
            sources("host-only", paths, pcm, tracks, captures)
        with service(host_only, *paths, **remote):
            sources("host-only", paths, pcm, tracks, captures)

    assert not any(captures.iterdir())
    with service(host, *paths, **missing):
        expect_failure("unavailable standalone ALSA device", captures)
    with service(target, **missing), service(host, *paths, **remote):
        expect_failure("unavailable Target ALSA device", captures)
    with service(host, *paths, **remote):
        expect_failure("offline Target", captures)


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Playback verification requires Python assertions")
    with tempfile.TemporaryDirectory() as temp:
        run(Path(temp), *sys.argv[1:])
