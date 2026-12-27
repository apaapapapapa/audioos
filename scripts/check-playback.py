"""Exercise packaged binaries with a private ALSA file sink, never a real sound card."""

import http.client
import json
import os
import select
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import wave
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def service(*args, **settings):
    env = {k: v for k, v in os.environ.items() if not k.startswith("AUDIOOS_")}
    env.update(settings)
    with subprocess.Popen(args, stdout=subprocess.PIPE, env=env, text=True) as proc:
        try:
            assert select.select([proc.stdout], [], [], 5)[0], "startup timed out"
            line = proc.stdout.readline()
            assert "AudioOS" in line, f"failed to start {args[0]}"
            print(line.strip())
            yield
        finally:
            proc.terminate()


def api(path, method="GET", body=None, expected=200):
    request = urllib.request.Request(
        "http://127.0.0.1:8787/api/" + path, method=method,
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


def compare(mode, pcm, capture):
    info = api("events")
    assert info["mode"] == mode
    assert [t["title"] for t in info["tracks"]] == ["16", "24", "32"]
    assert all(set(t) == {"id", "title", "durationMs"} for t in info["tracks"])
    api("queue", "PUT", queue(42), 422)
    for i, data in enumerate(pcm, start=1):
        started = api("queue", "PUT", queue(i))
        assert started["playing"] and started["durationMs"] == info["tracks"][i-1]["durationMs"]
        deadline = time.monotonic() + 5
        while (state := api("status"))["playing"]:
            assert time.monotonic() < deadline, "playback did not finish"
            time.sleep(0.01)
        assert not state["failed"] and state["elapsedMs"] == started["durationMs"]
        assert capture.read_bytes() == data, f"PCM mismatch on track {i}"
        capture.unlink()
        assert api("command", "POST", "stop")["elapsedMs"] == 0
    print(f"{mode}: ALSA captured identical 16/24/32-bit PCM")


def check_resume(host, path, expected):
    """Pace a remote output so a pause can be requested inside a known PCM block."""
    played = bytearray()
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(5)
        address = f"127.0.0.1:{server.getsockname()[1]}"
        with service(host, path, AUDIOOS_MODE="host-only", AUDIOOS_TARGET_ADDR=address):
            control = http.client.HTTPConnection("127.0.0.1", 8787, timeout=5)
            headers = {"Content-Type": "application/json"}
            for first in (True, False):
                if first:
                    control.request("PUT", "/api/queue", json.dumps(queue(1)), headers)
                else:
                    control.request("POST", "/api/command", '"play"', headers)
                with server.accept()[0] as client:
                    client.settimeout(5)
                    with client.makefile("rb") as source:
                        assert source.read(10) == b"AOS1" + (44100).to_bytes(4, "big") + bytes([0, 16])
                        client.sendall(bytes([1]))
                        assert json.load(control.getresponse())["playing"]
                        pause = first
                        while True:
                            header = source.read(2)
                            assert len(header) == 2
                            frames = int.from_bytes(header, "big")
                            if not frames:
                                client.sendall(bytes([1]))
                                break
                            played.extend(source.read(4 * frames))
                            if pause:
                                control.request("POST", "/api/command", '"pause"', headers)
                                pause = False
                            if first:
                                time.sleep(0.01)
                            client.sendall(bytes([1]))
                if first:
                    state = json.load(control.getresponse())
                    assert not state["playing"] and 0 < state["elapsedMs"] < state["durationMs"]
            control.close()
            assert played == expected, "pause/resume skipped or repeated PCM frames"
            print("pause/resume: all frames preserved")


def run(root, host, target, host_only):
    capture = root / "capture.raw"
    config = root / "alsa.conf"
    config.write_text(f'''
pcm.null {{ type null }}
pcm.hw {{
    @args [ CARD DEV ]
    @args.CARD {{ type string }}
    @args.DEV {{ type integer }}
    type file
    slave.pcm "null"
    file "{capture}"
    format "raw"
}}
''')
    output = dict(ALSA_CONFIG_PATH=str(config), AUDIOOS_DEVICE="hw:TEST,0")
    remote = dict(AUDIOOS_MODE="host-only", AUDIOOS_TARGET_ADDR="127.0.0.1:8788",
                  ALSA_CONFIG_PATH=str(config))
    paths, pcm = [], []
    for width, rate in [(2, 44100), (3, 96000), (4, 192000)]:
        path = root / f"{width*8}.wav"
        paths.append(path)
        # Byte patterns include partial final blocks, with no music or test tones.
        pcm.append(bytes(range(256)) * (width * 83))
        with wave.open(str(path), "wb") as f:
            f.setparams((2, width, rate, 0, "NONE", ""))
            f.writeframes(pcm[-1])

    check_resume(host_only, paths[0], pcm[0])
    with service(host, *paths, **output):
        compare("standalone", pcm, capture)

    playlist = root / "playlist.txt"
    playlist.write_text("\n".join(p.name for p in paths))
    with service(target, **output):
        # A malformed connection must not take down the receiver.
        with socket.create_connection(("127.0.0.1", 8788), timeout=3) as sock:
            sock.sendall(b"AOS1" + bytes(6))
            assert not sock.recv(1)
        with service(host, AUDIOOS_PLAYLIST=str(playlist), **remote):
            compare("host-only", pcm, capture)
        with service(host_only, *paths, AUDIOOS_TARGET_ADDR=remote["AUDIOOS_TARGET_ADDR"]):
            compare("host-only", pcm, capture)

    with service(host, *paths, **remote):
        api("queue", "PUT", queue(1), 502)
        stopped = api("status")
        assert stopped["failed"] and not stopped["playing"]
        assert not capture.exists()
        print("offline Target: error reported without local playback")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        run(Path(temp), *sys.argv[1:])
