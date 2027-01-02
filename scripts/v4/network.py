"""Apply one impairment at a time to the Host's private audio link."""

import argparse
import array
import fcntl
import json
import os
import subprocess
import tempfile
import termios
import time
from contextlib import contextmanager
from pathlib import Path

from rig import BPS, Capture, api, check_lan, fixture, host, require, target, wait_for

SECONDS = 300
CONDITIONS = {"delay": ["delay", "20ms"], "clock": ["delay", "20ms"], "loss": ["loss", "1%"]}
# The original FIFO reader consumes up to 4096 bytes (21.33 ms) per read.
# Allow two 20 ms audio blocks for sampling granularity and scheduling jitter.
MAX_DRIFT = 0.040


class PeriodCapture(Capture):
    """Additional test: demand 10 ms of PCM per tick from a small kernel FIFO."""

    def __init__(self, folder):
        super().__init__(folder)
        self.ticks = []
        self.capacity = 0

    def consume(self):
        self.capacity = fcntl.fcntl(self.fd, fcntl.F_SETPIPE_SZ, 16384)
        pending = array.array("i", [0])

        def available():
            fcntl.ioctl(self.fd, termios.FIONREAD, pending)
            return pending[0]

        period = BPS // 100
        # Prime with real frames. Start before the impairment is applied.
        while available() < 4 * period:
            if self.stop.wait(0.001):
                return
        deadline = time.monotonic()
        with self.path.open("wb", buffering=0) as f:
            while not self.stop.is_set():
                deadline += 0.010
                if self.stop.wait(max(0, deadline - time.monotonic())):
                    break
                ready = available()
                now = time.monotonic()
                self.ticks.append((now, ready, now - deadline))
                if ready:
                    # No silence insertion and no resetting the clock on a short read.
                    chunk = os.read(self.fd, min(ready, period))
                    f.write(chunk)
                    self.size += len(chunk)

    def verify(self, start, end):
        ticks = [(ready, late) for t, ready, late in self.ticks if start <= t < end]
        require(self.capacity == 16384 and ticks, "Missing bounded FIFO measurements")
        missed = sum(ready < BPS // 100 for ready, _ in ticks)
        minimum = min(ready for ready, _ in ticks) * 1000 / BPS
        late_ms = max(late for _, late in ticks) * 1000
        print(
            f"FIFO={self.capacity} bytes, {len(ticks)} ticks at 10ms, short reads={missed}, "
            f"minimum before read={minimum:.3f}ms, maximum tick lateness={late_ms:.3f}ms"
        )
        require(missed == 0, "Insufficient PCM at a playback tick")
        require(abs(len(ticks) * 0.010 - (end - start)) <= MAX_DRIFT, "Playback clock stalled")


def stats():
    qdiscs = json.loads(subprocess.check_output(["tc", "-j", "-s", "qdisc", "show", "dev", "audio0"]))
    q = next(q for q in qdiscs if q["kind"] == "netem" and q.get("root"))
    print(f"netem options={q['options']} packets={q['packets']} drops={q['drops']}")
    return q


@contextmanager
def impairment(condition):
    check_lan()
    cmd = ["sudo", "-n", "tc", "qdisc"]
    link = ["dev", "audio0", "root"]
    print(f"Applying {CONDITIONS[condition]} on Host egress only")
    subprocess.run(cmd + ["add", *link, "netem", *CONDITIONS[condition]], check=True)
    try:
        yield
    finally:
        subprocess.run(cmd + ["del", *link], check=True)


def run(condition):
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        path = fixture(folder, 1, SECONDS + 10)
        capture = PeriodCapture if condition == "clock" else Capture
        with capture(folder) as sink, target(sink), host([path]):
            queued = api("queue", {"index": 0, "tracks": [{"id": 1, "durationMs": 1}]})
            require(queued["playing"], queued)
            wait_for(lambda: sink.size >= BPS)
            with impairment(condition):
                before = stats()
                first = sink.size
                started = time.monotonic()
                peak = 0.0
                elapsed = 0.0
                while elapsed < SECONDS:
                    left = max(0.0, SECONDS - (time.monotonic() - started))
                    time.sleep(min(5, left))
                    ended = time.monotonic()
                    elapsed = ended - started
                    captured = (sink.size - first) / BPS
                    peak = max(peak, abs(elapsed - captured))
                    state = api()
                    require(state["playing"] and not state["failed"], state)
                pcm_ms = sink.size * 1000 // BPS
                require(abs(state["elapsedMs"] - pcm_ms) <= 1000, f"Host {state}, PCM {pcm_ms}ms")
                print(f"After impairment window: Host={state['elapsedMs']}ms PCM={pcm_ms}ms")
                end = stats()
                packets = end["packets"] - before["packets"]
                lost = end["drops"] - before["drops"]
                require(packets > 0 and sink.size > first, "No audio traversed the link")
                require(lost > 0 if condition == "loss" else lost == 0, f"Unexpected drops: {lost}")
                print(
                    f"{condition}: {elapsed:.6f}s, {packets} sent, {lost} dropped, "
                    f"captured {captured:.6f}s of PCM, drift={(elapsed - captured) * 1000:.3f}ms, "
                    f"peak absolute drift at 5s samples={peak * 1000:.3f}ms"
                )
            wait_for(lambda: not api()["playing"], timeout=360)
            final = api()
            require(not final["failed"] and final["elapsedMs"] == (SECONDS + 10) * 1000, final)
            sink.compare([path])
            if isinstance(sink, PeriodCapture):
                sink.verify(started, ended)
            require(elapsed >= SECONDS, "Short impairment window")
            require(peak <= MAX_DRIFT, "PCM supply did not keep up with the playback clock")
    print(f"V4_{condition.upper()}_PASS")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("condition", choices=CONDITIONS)
    run(cli.parse_args().condition)
