"""Linux V4 rig. Real packaged services, stereo 48 kHz/16-bit counters and a paced ALSA FIFO."""

import array
import json
import os
import select
import subprocess
import sys
import threading
import time
import urllib.request
import wave
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / "target/v4"
NS = os.getenv("V4_TARGET_NS")
SINK = "192.0.2.2" if NS else "127.0.0.1"
RATE = 48000
BPS = RATE * 4


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def check_lan():
    require(NS and NS.startswith("aos-t-") and os.geteuid() != 0, "Use scripts/v4/lan.sh")
    links = json.loads(subprocess.check_output(["ip", "-j", "addr", "show", "dev", "audio0"]))
    require(any(a["local"] == "192.0.2.1" for a in links[0]["addr_info"]), "Wrong network")
    require(not subprocess.check_output(["ip", "route", "show", "default"]), "External route")


def remote(*args):
    if not NS:
        return list(args)
    return [
        "sudo",
        "-n",
        "ip",
        "netns",
        "exec",
        NS,
        "setpriv",
        f"--reuid={os.getuid()}",
        f"--regid={os.getgid()}",
        "--init-groups",
        *args,
    ]


def fixture(folder, index, seconds):
    """Different, position-dependent frame values even across a track boundary."""
    path = folder / f"V4-{index}.wav"
    with wave.open(str(path), "wb") as f:
        f.setparams((2, 2, RATE, 0, "NONE", ""))
        for second in range(seconds):
            start = index * 100_000_000 + second * RATE
            data = array.array("I", range(start, start + RATE))
            require(data.itemsize == 4, "Need 32-bit unsigned int")
            if sys.byteorder != "little":
                data.byteswap()
            f.writeframesraw(data)
    return path


def api(path="status", body=None):
    req = urllib.request.Request(
        "http://127.0.0.1:8787/api/" + path,
        data=json.dumps(body).encode() if body is not None else None,
        method="PUT" if path == "queue" else None,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=6) as response:
        return json.load(response)


def wait_for(predicate, timeout=8):
    end = time.monotonic() + timeout
    while not (result := predicate()):
        require(time.monotonic() < end, f"Timeout: {predicate}")
        time.sleep(0.03)
    return result


@contextmanager
def service(command):
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, text=True)
    assert proc.stdout
    try:
        require(select.select([proc.stdout], [], [], 10)[0], "Service startup timeout")
        line = proc.stdout.readline().strip()
        require("AudioOS" in line, f"Service did not start: {line}")
        print(line, flush=True)
        yield proc
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=8)
        proc.stdout.close()


def host(paths, port=8788):
    return service(
        [
            "env",
            "AUDIOOS_MODE=host-only",
            f"AUDIOOS_TARGET_ADDR={SINK}:{port}",
            BIN / "host-only/usr/bin/audioos-host",
            *paths,
        ]
    )


def target(capture):
    return service(
        remote(
            "env",
            f"ALSA_CONFIG_PATH={capture.config}",
            "AUDIOOS_DEVICE=hw:V4,0",
            f"AUDIOOS_LISTEN={SINK}:8788",
            "AUDIOOS_HOST_IP=192.0.2.1",
            BIN / "target/usr/bin/audioos-target",
        )
    )


class Capture:
    """One continuous FIFO preserves duplicates and any unexpected second playback."""

    def __init__(self, folder):
        self.path = folder / "received.raw"
        self.config = folder / "alsa.conf"
        self.pipe = folder / "48000-S16_LE-2.raw"
        os.mkfifo(self.pipe)
        self.config.write_text(f"""
pcm.V4 {{ type null }}
pcm.hw {{
    @args [ CARD DEV ]
    @args.CARD {{ type string }}
    @args.DEV {{ type integer }}
    type file
    slave.pcm $CARD
    file "{folder}/%r-%f-%c.raw"
    format "raw"
}}
""")
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.consume, daemon=True)
        self.size = 0

    def __enter__(self):
        self.fd = os.open(self.pipe, os.O_RDWR | os.O_NONBLOCK)
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join()
        os.close(self.fd)

    def consume(self):
        deadline = time.monotonic()
        with self.path.open("wb", buffering=0) as f:
            while not self.stop.is_set():
                if not select.select([self.fd], [], [], 0.1)[0]:
                    continue
                chunk = os.read(self.fd, 4096)
                f.write(chunk)
                self.size += len(chunk)
                # Pace against a monotonic clock. No catch-up burst after a long outage.
                deadline = max(deadline, time.monotonic() - 0.1) + len(chunk) / BPS
                self.stop.wait(max(0, deadline - time.monotonic()))

    def compare(self, paths, offset=0):
        expected = sum(p.stat().st_size - 44 for p in paths)
        wait_for(lambda: self.size >= offset + expected)
        time.sleep(0.3)
        require(self.size == offset + expected, f"Unexpected length {self.size - offset} vs {expected}")
        with self.path.open("rb") as received:
            received.seek(offset)
            for path in paths:
                with wave.open(str(path)) as wav:
                    while data := wav.readframes(RATE):
                        pos = received.tell()
                        require(received.read(len(data)) == data, f"PCM mismatch at byte {pos}")
            require(not received.read(1), "Extra PCM after playback")
        print(f"PCM identical: {expected // 4} frames, {expected} bytes; no missing or repeated data")
