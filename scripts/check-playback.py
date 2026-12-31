"""Exercise packaged binaries with private ALSA file sinks, never a real sound card."""

import fcntl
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

# Keep the 32-bit regression separate from the four V1 formats.
FORMATS = [(44100, 16), (48000, 16), (96000, 24), (192000, 24), (192000, 32)]
FRAMES = 32771  # A partial last block at every rate, under 2**16 unique frames.


def environment(settings):
    return {k: v for k, v in os.environ.items() if not k.startswith("AUDIOOS_")} | settings


@contextmanager
def service(*args, **settings):
    with subprocess.Popen(args, stdout=subprocess.PIPE, env=environment(settings), text=True) as proc:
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


def wait_stopped(track):
    deadline = time.monotonic() + 5
    while (state := api("status"))["playing"]:
        assert time.monotonic() < deadline, "playback did not finish"
        time.sleep(0.01)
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


def check_resume(capture, track, expected):
    """Backpressure the actual ALSA writer until pause has been submitted."""
    os.mkfifo(capture)
    with os.fdopen(os.open(capture, os.O_RDONLY | os.O_NONBLOCK), "rb", buffering=0) as pipe:
        fcntl.fcntl(pipe, fcntl.F_SETPIPE_SZ, 4096)
        assert api("queue", "PUT", queue(track["id"]))["playing"]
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
        assert api("command", "POST", "play")["playing"]
        rest = read_pipe(pipe)
        wait_stopped(track)
        assert first + rest == expected, f"pause/resume PCM mismatch: {track}"
    capture.unlink()


def compare(mode, pcm, tracks, captures):
    info = api("events")
    assert info["mode"] == mode and info["tracks"] == tracks, info
    api("queue", "PUT", queue(42), 422)
    for track, data, (rate, bits) in zip(tracks, pcm, FORMATS, strict=True):
        # ALSA expands these fields using the negotiated parameters, not the WAV header.
        encoding = {16: "S16_LE", 24: "S24_3LE", 32: "S32_LE"}[bits]
        capture = captures / f"{rate}-{encoding}-2.raw"
        started = api("queue", "PUT", queue(track["id"]))
        assert started["playing"] and started["trackId"] == track["id"], started
        assert started["durationMs"] == track["durationMs"]
        wait_stopped(track)
        assert capture.read_bytes() == data, f"PCM mismatch: {track}"
        capture.unlink()
        assert api("command", "POST", "stop")["elapsedMs"] == 0
        check_resume(capture, track, data)
        print(f"{mode} id={track['id']} {track['title']}: ALSA captured identical PCM, "
              f"pause/resume: all frames preserved ({FRAMES}, {encoding})")


def expect_failure(label, captures):
    api("queue", "PUT", queue(1), 502)
    stopped = api("status")
    assert stopped["failed"] and not stopped["playing"], stopped
    assert not any(captures.iterdir()), label
    print(f"{label}: HTTP 502, stopped without playback")


def run(root, host, target, host_only):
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
    remote = dict(AUDIOOS_MODE="host-only", AUDIOOS_TARGET_ADDR="127.0.0.1:8788",
                  ALSA_CONFIG_PATH=str(config))
    paths, pcm, tracks = fixtures(root)

    invalid = root / "unsupported.wav"
    with wave.open(str(invalid), "wb") as f:
        f.setparams((2, 1, 48000, 0, "NONE", ""))
        f.writeframes(bytes(128))
    for settings in (output, remote):
        rejected = subprocess.run([host, invalid], env=environment(settings), timeout=5,
                                  capture_output=True, text=True)
        assert rejected.returncode != 0 and "expected stereo PCM WAV" in rejected.stderr
        assert not any(captures.iterdir())
    print("unsupported 8-bit input rejected at startup in both modes")

    with service(host, *paths, **output):
        compare("standalone", pcm, tracks, captures)

    playlist = root / "playlist.txt"
    playlist.write_text("\n".join(p.name for p in paths))
    with service(target, **output):
        # A malformed connection must not take down the receiver.
        with socket.create_connection(("127.0.0.1", 8788), timeout=3) as sock:
            sock.sendall(b"AOS1" + bytes(6))
            assert not sock.recv(1)
        assert not any(captures.iterdir())
        with service(host, AUDIOOS_PLAYLIST=str(playlist), **remote):
            compare("host-only", pcm, tracks, captures)
        with service(host_only, *paths, **remote):
            compare("host-only", pcm, tracks, captures)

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
