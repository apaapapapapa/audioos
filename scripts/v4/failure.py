"""Interrupt real playback at its output or at a read-only network mount."""

import argparse
import json
import os
import socket
import subprocess
import tempfile
import time
import urllib.request
import wave
from contextlib import ExitStack, contextmanager
from pathlib import Path

from rig import BPS, SINK, Capture, api, check_lan, fixture, host, remote, require, service, target, wait_for

PORT = 12222
QUEUE = {"index": 0, "tracks": [{"id": 1, "durationMs": 1}]}


def serve(directory):
    # Single read-only SFTP session on a private veth. No sshd, credentials or external listener.
    require(
        os.geteuid() != 0 and not subprocess.check_output(["ip", "route", "show", "default"]),
        "Run the fixture only inside the isolated Target namespace",
    )
    with socket.create_server(("192.0.2.2", PORT)) as listener:
        print("AudioOS test source ready", flush=True)
        conn, peer = listener.accept()
    require(peer[0] == "192.0.2.1", peer)
    with conn:
        os.dup2(conn.fileno(), 0)
        os.dup2(conn.fileno(), 1)
    os.execv("/usr/lib/openssh/sftp-server", ["sftp-server", "-R", "-d", directory])


@contextmanager
def share(folder, mount):
    # Tear down the serving process first, so an already-open descriptor sees a real read error.
    client = None
    try:
        with service(remote("python3", "-u", __file__, "serve", str(folder))):
            opts = f"ro,directport={PORT},direct_io,dir_cache=no"
            client = subprocess.Popen(["sshfs", "-f", "-o", opts, f"{SINK}:{folder}", mount])
            wait_for(lambda: os.path.ismount(mount))
            yield
    finally:
        if client is not None:
            try:
                client.wait(timeout=5)
            except subprocess.TimeoutExpired:
                client.terminate()
                client.wait(timeout=5)
            if f" {mount} " in Path("/proc/self/mountinfo").read_text():
                subprocess.run(["fusermount3", "-uz", mount], check=True)


def event(stream):
    for line in stream:
        if line.startswith(b"data:"):
            return json.loads(line[5:])
    raise RuntimeError("Lost SSE notification channel")


def failed(data):
    return data["failed"] and not data["playing"] and data["trackId"] == 1


def run(kind, smoke):
    if not smoke:
        check_lan()
    with tempfile.TemporaryDirectory() as temp, ExitStack() as keep:
        root = Path(temp)
        source, mount = root / "source", root / "mount"
        source.mkdir()
        mount.mkdir()
        path = fixture(source, 1, 8)
        sink = keep.enter_context(Capture(root))
        broken = keep.enter_context(ExitStack())
        receiver = (broken if kind == "target" else keep).enter_context(target(sink))
        if kind == "source":
            broken.enter_context(share(source, mount))
        player = keep.enter_context(host([mount / path.name if kind == "source" else path]))
        events = keep.enter_context(urllib.request.urlopen("http://127.0.0.1:8787/api/events", timeout=20))
        require(not event(events)["playing"], "Unexpected initial playback")
        require(api("queue", QUEUE)["playing"] and event(events)["playing"], "Start failed")
        wait_for(lambda: sink.size >= BPS)
        require(api()["playing"], "Fault must occur during playback")
        started = time.monotonic()
        broken.close()
        stopped = event(events)
        latency = time.monotonic() - started
        require(failed(stopped) and failed(api()), stopped)
        require(player.poll() is None, "Host died")
        if kind == "source":
            require(receiver.poll() is None, "Target died during source loss")
        print(f"{kind} disconnected: SSE failed=true, playing=false after {latency:.3f}s")
        time.sleep(0.5)
        offset = sink.size
        require(BPS <= offset < 8 * BPS and offset % 4 == 0, offset)
        with wave.open(str(path), "rb") as wav:
            require(sink.path.read_bytes() == wav.readframes(offset // 4), "Wrong prefix")
        time.sleep(1)
        require(failed(api()) and sink.size == offset, "Did not remain stopped during outage")
        if kind == "target":
            keep.enter_context(target(sink))
        else:
            keep.enter_context(share(source, mount))
        time.sleep(2)
        require(failed(api()) and sink.size == offset, "Uncommanded restart on recovery")
        require(api("queue", QUEUE)["playing"] and event(events)["playing"], "Restart failed")
        done = event(events)
        require(not done["playing"] and not done["failed"] and done["elapsedMs"] == 8000, done)
        sink.compare([path], offset)
        print(f"Stopped at {offset // 4} captured frames; spontaneous restarts=0, requested replays=1")
    print("Fault smoke passed (not V4)" if smoke else f"V4_{kind.upper()}_PASS")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("kind", choices=["target", "source", "serve"])
    cli.add_argument("directory", nargs="?")
    cli.add_argument("--smoke", action="store_true", help="Local Target-stop development check")
    args = cli.parse_args()
    if args.kind == "serve":
        serve(args.directory)
    else:
        require(not args.smoke or args.kind == "target", "Only Target smoke runs on loopback")
        run(args.kind, args.smoke)
