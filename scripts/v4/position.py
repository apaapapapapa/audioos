"""Regression: a newly connected controller must not count a stalled block as played."""
import json
import socket
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rig import NS, api, fixture, host, require


def position(ms):
    with urllib.request.urlopen("http://127.0.0.1:8787/api/events", timeout=2) as sse:
        event = json.loads(sse.readline().removeprefix(b"data:"))
    for snapshot in (api(), event):
        require(snapshot["trackId"] == 1 and snapshot["playing"] and not snapshot["failed"]
                and snapshot["elapsedMs"] == ms, snapshot)
    print(f"Confirmed {ms}ms of PCM: both status and a new event stream report {ms}ms")


def run():
    require(not NS, "This protocol test needs a loopback peer")
    with tempfile.TemporaryDirectory() as temp, socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(5)
        path = fixture(Path(temp), 1, 5)
        with host([path], listener.getsockname()[1]), ThreadPoolExecutor(1) as pool:
            started = pool.submit(api, "queue", {"index": 0, "tracks": [{"id": 1, "durationMs": 1}]})
            conn, _ = listener.accept()
            with conn, conn.makefile("rb") as stream:
                conn.settimeout(2)
                require(stream.read(10) == b"AOS1\x00\x00\xbb\x80\x00\x10", "Wrong format")
                conn.sendall(b"\x01")
                require(started.result()["playing"], "Did not start")
                for i in range(250):
                    count = int.from_bytes(stream.read(2), "big")
                    require(count == 960 and len(stream.read(count * 4)) == count * 4, "Bad block")
                    if i == 5:
                        time.sleep(1.35)  # Leave the sixth 20ms block unacknowledged.
                        position(100)
                    if i == 6:
                        position(120)
                    conn.sendall(b"\x01")
                require(stream.read(2) == b"\x00\x00", "Missing end marker")
                conn.sendall(b"\x01")


if __name__ == "__main__":
    run()
