"""Runs only inside the diskless guest, with a single emulated USB sound card."""

import ctypes
import os
import time
import wave
from pathlib import Path

# build.sh copies scripts/check-playback.py into the guest under this name.
from check_playback import api, queue, run, service, wait_stopped  # type: ignore[import-not-found]

HOST = "/test/host/usr/bin/audioos-host"
TARGET = "/test/target/usr/bin/audioos-target"
SENDER = "/test/host-only/usr/bin/audioos-host"
PLUGINS = "/test/plugins"
CARD = Path("/proc/asound/card0")
DEVICE = Path("/dev/snd/pcmC0D0p")
PR_CAPBSET_DROP, CAP_IPC_LOCK = 24, 14  # linux/prctl.h, linux/capability.h


def wait_for(predicate, description):
    deadline = time.monotonic() + 10
    while not predicate():
        if time.monotonic() >= deadline:
            raise TimeoutError(description)
        time.sleep(0.05)


def usb_check():
    wait_for(DEVICE.exists, "USB audio device did not appear")
    print(Path("/proc/asound/cards").read_text())
    print((CARD / "stream0").read_text())
    wav = Path("/tmp/usb.wav")
    with wave.open(str(wav), "wb") as f:
        f.setparams((2, 2, 48000, 0, "NONE", ""))
        f.writeframes(bytes(48000 * 4 * 2))
    pcm = CARD / "pcm0p/sub0"

    def start():
        state = api("queue", "PUT", queue(1))
        assert state["playing"] and state["durationMs"] == 2000
        wait_for(lambda: "RUNNING" in (pcm / "status").read_text(), "USB PCM did not run")
        params = (pcm / "hw_params").read_text()
        assert "format: S16_LE" in params and "rate: 48000 " in params and "channels: 2" in params
        print(params)

    with service(HOST, wav, AUDIOOS_DEVICE="hw:0,0"):
        start()
        print("AUDIOOS_UNPLUG", flush=True)
        wait_for(lambda: not DEVICE.exists() and api("status")["failed"], "no USB loss notification")
        stopped = api("status")
        assert not stopped["playing"] and stopped["failed"], stopped
        print("USB detached, Host reported", stopped)
        print("AUDIOOS_REPLUG", flush=True)
        wait_for(DEVICE.exists, "USB audio device did not return")
        assert not api("status")["playing"], "unexpected automatic playback"
        start()
        wait_stopped({"id": 1, "durationMs": 2000})
        print("USB reattached, explicit 48000-16 playback completed")


if __name__ == "__main__":
    assert os.uname().machine == "aarch64"
    # Root ignores the page lock limit. Services started from here obey it like a regular user.
    assert ctypes.CDLL(None).prctl(PR_CAPBSET_DROP, CAP_IPC_LOCK, 0, 0, 0) == 0
    print("Running V1 against the packaged arm64 services", flush=True)
    run(Path("/tmp"), HOST, TARGET, SENDER, PLUGINS)
    print("AUDIOOS_V1_PASS")
    usb_check()
