"""V6 functional checks against the paced ALSA sink. No physical DAC or endurance run."""

import array
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "v5"))
import run as clock

# Different data on each same-format reopen. Return to the first ID once.
IDS = [1, 5, 2, 6, 3, 7, 4, 8, 1]
SECONDS = 1


def measure(root, mode, buffer_ms):
    files = clock.prepare(root, IDS, SECONDS)
    sizes = [path.stat().st_size - 44 for path in files]  # Fixtures have a 44-byte header.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AUDIOOS_", "ALSA_"))}
    env.update(
        AUDIOOS_SOURCE_MODE=mode,
        AUDIOOS_DEVICE="hw:V5,0",
        AUDIOOS_ALSA_BUFFER_MS=str(buffer_ms),
        ALSA_PLUGIN_DIR=str(clock.ALSA.parent),
        ALSA_CONFIG_PATH=str(root / "alsa.conf"),
    )
    with (
        (root / "plan").open("rb") as plan,
        (root / "events").open("xb") as events,
        (root / "times").open("xb") as times,
    ):
        fds = dict(V5_PLAN=plan.fileno(), V5_EVENTS=events.fileno(), V5_TIMES=times.fileno())
        env.update({k: str(v) for k, v in fds.items()})
        with subprocess.Popen([clock.HOST, *files], env=env, pass_fds=tuple(fds.values())) as host:
            try:
                clock.configure(host, False)
                queue = {"index": 0, "tracks": [{"id": k, "durationMs": SECONDS * 1000} for k in IDS]}
                start, wall = time.monotonic_ns(), time.time_ns()
                status = clock.request(queue)
                clock.check(status["loading"] and not status["playing"], "expected preload")
                seen = []
                while status["loading"] or status["playing"]:
                    clock.check(time.monotonic_ns() - start < 30 * clock.NS, "playback timeout")
                    clock.check(status["sourceMode"] == mode, status)
                    if status["playing"]:
                        key = status["trackId"]
                        expected = sizes[key - 1] if mode == "track" else sum(sizes)
                        clock.check(status["memoryBytes"] == expected, status)
                        if not seen or seen[-1] != key:
                            seen.append(key)
                            # Truncating even an open file must not change loaded PCM.
                            if mode == "album" and len(seen) == 1:
                                for path in files:
                                    path.write_bytes(b"")
                            if mode == "track" and key not in IDS[len(seen) :]:
                                files[key - 1].write_bytes(b"")
                    time.sleep(0.05)
                    status = clock.request()
                end, elapsed = time.monotonic_ns(), time.time_ns() - wall
                clock.check(seen == IDS, seen)
                clock.check(
                    status["memoryBytes"] == 0
                    and status["trackId"] == IDS[-1]
                    and status["elapsedMs"] == status["durationMs"] == SECONDS * 1000,
                    status,
                )
                clock.check(
                    os.lseek(plan.fileno(), 0, os.SEEK_CUR) == len(IDS) * clock.ROW.size, "incomplete ALSA plan"
                )
            finally:
                host.terminate()
    samples = array.array("Q")
    samples.frombytes((root / "times").read_bytes())
    result = clock.evaluate((root / "events").read_text(), samples, IDS, SECONDS, start, end, elapsed, buffer_ms)
    print("V6 timed", mode, buffer_ms, json.dumps(result, sort_keys=True), flush=True)
    return result["shortages"] == 0


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        results = [measure(Path(temp) / f"{mode}-{ms}", mode, ms) for ms in (80, 500) for mode in ("track", "album")]
        clock.check(all(results), "ALSA buffer exhausted")
