"""Optional V6 capacity test. Reserve at least 1 GiB of free RAM. No DAC required."""

import os
import struct
import sys
import tempfile
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "v4"))
from rig import BPS, Capture, api, host, require, target, wait_for

MARKER = 8192


def sparse(folder, key, rate, bits, seconds):
    """Unique markers followed by silence. Host must still allocate and read every frame."""
    path = folder / f"source-{key}.wav"
    width = bits // 4
    size = width * rate * seconds
    with path.open("wb") as f:
        f.write(
            struct.pack(
                "<4sI4s4sIHHIIHH4sI",
                b"RIFF",
                36 + size,
                b"WAVE",
                b"fmt ",
                16,
                1,
                2,
                rate,
                rate * width,
                width,
                bits,
                b"data",
                size,
            )
        )
        f.write(bytes([key]) * MARKER)
        f.truncate(size + 44)
    return path


def queue(ids, index=0):
    return {"tracks": [{"id": key, "durationMs": 1} for key in ids], "index": index}


def rss(pid):
    status = Path(f"/proc/{pid}/status").read_text().splitlines()
    return int(next(line for line in status if line.startswith("VmRSS:")).split()[1])


def reject_large():
    try:
        api("queue", queue([13]))
    except urllib.error.HTTPError as error:
        require(error.code == 413, error)
        return
    raise RuntimeError("Oversized replacement accepted")


def verify(sink, proc, paths, size):
    state = api()
    require(state["sourceMode"] == "album" and state["memoryLimitBytes"] == 2**30, state)
    baseline = rss(proc.pid)
    reject_large()
    require(api()["trackId"] is None and sink.size == 0, "Unexpected output")
    trial = queue(range(1, 13), 6)
    require(api("queue", trial)["loading"], "Did not preload")
    wait_for(lambda: api()["playing"] and sink.size >= MARKER, timeout=30)
    state = api()
    full = rss(proc.pid)
    require(state["trackId"] == 7 and state["memoryBytes"] == size, state)
    require(sink.path.read_bytes()[:MARKER] == bytes([7]) * MARKER, "Wrong starting track")
    reject_large()
    state = api()
    require(state["trackId"] == 7 and state["playing"] and state["memoryBytes"] == size, state)
    for path in paths:
        path.unlink()
    paused = api("command", "pause")
    require(paused["paused"] and paused["memoryBytes"] == size and not paused["failed"], paused)
    new = api("queue", queue(range(1, 13), 11))
    require(new["playing"] and not new["failed"] and new["trackId"] == 12, new)

    # Pause drains complete 20 ms blocks. The Target's ACK can precede the
    # paced consumer: wait for the actual boundary instead of sleeping.
    boundary = paused["elapsedMs"] * BPS // 1000
    wait_for(lambda: sink.size >= boundary + MARKER)
    data = sink.path.read_bytes()
    require(
        data[MARKER:boundary] == bytes(boundary - MARKER)
        and data[boundary : boundary + MARKER] == bytes([12]) * MARKER,
        "Wrong PCM at the switch from track 7 to 12",
    )
    api("command", "pause")
    stopped = api("command", "stop")
    require(not stopped["playing"] and not stopped["failed"] and stopped["memoryBytes"] == 0, stopped)
    print(
        f"V6 capacity: {size} PCM bytes, offline switch at byte {boundary}, "
        f"Host RSS KiB before/loaded/stopped: {baseline}/{full}/{rss(proc.pid)}"
    )


if __name__ == "__main__":
    for name in list(os.environ):
        if name.startswith(("AUDIOOS_", "ALSA_")):
            del os.environ[name]
    os.environ["AUDIOOS_SOURCE_MODE"] = "album"
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        album = [sparse(folder, i, 48000, 16, 300) for i in range(1, 13)]
        oversized = sparse(folder, 13, 192000, 24, 3600)
        with Capture(folder) as capture, target(capture), host(album + [oversized]) as service:
            verify(capture, service, album, sum(path.stat().st_size - 44 for path in album))
