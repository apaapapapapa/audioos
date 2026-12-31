"""Apply one impairment at a time to the Host's private audio link."""
import argparse
import json
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from rig import BPS, Capture, api, check_lan, fixture, host, require, target, wait_for

SECONDS = 300
CONDITIONS = {"delay": ["delay", "20ms"], "loss": ["loss", "1%"]}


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
        with Capture(folder) as sink, target(sink), host([path]):
            queued = api("queue", {"index": 0, "tracks": [{"id": 1, "durationMs": 1}]})
            require(queued["playing"], queued)
            wait_for(lambda: sink.size >= BPS)
            with impairment(condition):
                before = stats()
                first = sink.size
                started = time.monotonic()
                while (left := SECONDS - (time.monotonic() - started)) > 0:
                    time.sleep(min(5, left))
                    state = api()
                    require(state["playing"] and not state["failed"], state)
                elapsed = time.monotonic() - started
                state = api()
                pcm_ms = sink.size * 1000 // BPS
                require(abs(state["elapsedMs"] - pcm_ms) <= 1000, f"Host {state}, PCM {pcm_ms}ms")
                print(f"After impairment window: Host={state['elapsedMs']}ms PCM={pcm_ms}ms")
                end = stats()
                packets = end["packets"] - before["packets"]
                lost = end["drops"] - before["drops"]
                require(packets > 0 and sink.size > first, "No audio traversed the link")
                require(lost > 0 if condition == "loss" else lost == 0, f"Unexpected drops: {lost}")
                print(f"{condition}: {elapsed:.3f}s, {packets} sent, {lost} dropped, "
                      f"captured {(sink.size - first) / BPS:.3f}s of PCM in this window")
            wait_for(lambda: not api()["playing"], timeout=360)
            final = api()
            require(not final["failed"] and final["elapsedMs"] == (SECONDS + 10) * 1000, final)
            sink.compare([path])
    print(f"V4_{condition.upper()}_PASS")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("condition", choices=CONDITIONS)
    run(cli.parse_args().condition)
