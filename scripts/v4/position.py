"""Bound the send window and ensure only acknowledged PCM advances the controller."""

import json
import select
import socket
import tempfile
import urllib.request
import wave
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from rig import NS, api, fixture, host, require, wait_for


def read_exact(conn, length):
    data = bytearray()
    while len(data) < length:
        chunk = conn.recv(length - len(data))
        require(chunk, "Sender disconnected early")
        data.extend(chunk)
    return data


def position(ms):
    with urllib.request.urlopen("http://127.0.0.1:8787/api/events", timeout=2) as sse:
        event = json.loads(sse.readline().removeprefix(b"data:"))
    for snapshot in (api(), event):
        require(
            snapshot["trackId"] == 1 and snapshot["playing"] and not snapshot["failed"] and snapshot["elapsedMs"] == ms,
            snapshot,
        )
    print(f"Confirmed {ms}ms of PCM: both status and a new event stream report {ms}ms")


@contextmanager
def peer(path):
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(5)
        with host([path], listener.getsockname()[1]), ThreadPoolExecutor(1) as pool:
            started = pool.submit(api, "queue", {"index": 0, "tracks": [{"id": 1, "durationMs": 1}]})
            conn, _ = listener.accept()
            with conn:
                conn.settimeout(2)
                require(read_exact(conn, 10) == b"AOS1\x00\x00\xbb\x80\x00\x10", "Wrong format")
                conn.sendall(b"\x01")
                require(started.result()["playing"], "Did not start")
                yield conn


def check_window(folder):
    with peer(fixture(folder, 1, 5)) as conn:
        for i in range(250):
            count = int.from_bytes(read_exact(conn, 2), "big")
            require(count == 960, "Bad block")
            read_exact(conn, count * 4)
            if i == 0:
                continue  # The second block must arrive before the first ACK.
            if i == 6:
                # Blocks 6 and 7 are pending. A third would exceed the window.
                require(not select.select([conn], [], [], 1.35)[0], "Unbounded send window")
                position(100)
            if i == 7:
                position(120)
            conn.sendall(b"\x01")  # Confirm the older of the two blocks.
        require(not select.select([conn], [], [], 0.1)[0], "Premature end marker")
        position(4980)
        conn.sendall(b"\x01")
        require(read_exact(conn, 2) == b"\x00\x00", "Missing end marker")
        conn.sendall(b"\x01")
        wait_for(lambda: not api()["playing"])
        final = api()
        require(not final["failed"] and final["elapsedMs"] == 5000, final)
        print("Two-block limit and separate final PCM/drain ACKs passed")


def check_rejection(folder, reject_drain):
    # A 960-frame block and a short 48-frame tail. Never count an unaccepted tail.
    path = folder / "tail.wav"
    data = bytes(960 * 4) + bytes([7]) * (48 * 4)
    with wave.open(str(path), "wb") as f:
        f.setparams((2, 2, 48000, 0, "NONE", ""))
        f.writeframes(data)
    with peer(path) as conn:
        for count, payload in ((960, data[:3840]), (48, data[3840:])):
            require(read_exact(conn, 2) == count.to_bytes(2, "big"), "Incorrect tail length")
            require(read_exact(conn, len(payload)) == payload, "Incorrect PCM")
        conn.sendall(b"\x01")
        if reject_drain:
            conn.sendall(b"\x01")
            require(read_exact(conn, 2) == b"\x00\x00", "No drain request")
        conn.sendall(b"\x00")
        wait_for(lambda: api()["failed"])
        final = api()
        expected = 21 if reject_drain else 20
        require(not final["playing"] and final["elapsedMs"] == expected, final)
        print(f"Rejected {'drain' if reject_drain else 'tail'}: stopped at {expected}ms")


if __name__ == "__main__":
    require(not NS, "This protocol test needs a loopback peer")
    with tempfile.TemporaryDirectory() as temp:
        check_window(Path(temp))
        check_rejection(Path(temp), False)
        check_rejection(Path(temp), True)
