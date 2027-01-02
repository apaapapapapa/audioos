"""Cold boot an isolated arm64 guest. Handle two explicit USB hotplug requests."""

import argparse
import json
import socket
import subprocess
import threading
import time
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "target/v2"
USB = {"driver": "usb-audio", "id": "dac", "bus": "usb.0", "audiodev": "silent"}


def command(stream, name, **arguments):
    """QMP events can arrive before the response to a command."""
    stream.write(json.dumps({"execute": name, "arguments": arguments}).encode() + b"\n")
    stream.flush()
    while "event" in (reply := json.loads(stream.readline())):
        pass
    if "return" not in reply:
        raise RuntimeError(reply)


def boot(number, stream, child):
    # Count guest instructions instead of relying on host scheduling for USB timing.
    args = [
        "qemu-system-aarch64",
        "-machine",
        "virt",
        "-cpu",
        "cortex-a72",
        "-accel",
        "tcg,thread=single",
        "-icount",
        "shift=1,sleep=off",
        "-smp",
        "1",
        "-m",
        "1024",
        "-nodefaults",
        "-nic",
        "none",
        "-no-reboot",
        "-display",
        "none",
        "-serial",
        "stdio",
        "-monitor",
        "none",
        "-chardev",
        f"socket,id=qmp,fd={child.fileno()}",
        "-mon",
        "chardev=qmp,mode=control",
        "-kernel",
        "Image",
        "-initrd",
        "initramfs.cpio.gz",
        "-append",
        "console=ttyAMA0 panic=1 quiet",
        "-object",
        "rng-random,id=rng,filename=/dev/urandom",
        "-device",
        "virtio-rng-pci,rng=rng",
        "-audiodev",
        "none,id=silent",
        "-device",
        "qemu-xhci,id=usb",
        "-device",
        "usb-audio,id=dac,bus=usb.0,audiodev=silent",
    ]
    started = time.monotonic()
    with (OUT / f"boot-{number}.log").open("w") as log:
        print(" ".join(args), file=log)
        with subprocess.Popen(
            args,
            cwd=OUT,
            pass_fds=(child.fileno(),),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        ) as vm:
            child.close()
            timer = threading.Timer(180, vm.kill)
            timer.start()
            expected = ["AUDIOOS_V1_PASS", "AUDIOOS_UNPLUG", "AUDIOOS_REPLUG", "AUDIOOS_V2_PASS"]
            try:
                if "QMP" not in json.loads(stream.readline()):
                    raise RuntimeError("No QMP greeting")
                command(stream, "qmp_capabilities")
                assert vm.stdout
                for line in vm.stdout:
                    print(line, end="", flush=True)
                    print(line, end="", file=log, flush=True)
                    marker = line.strip()
                    if not marker.startswith("AUDIOOS_"):
                        continue
                    if not expected or marker != expected.pop(0):
                        raise SystemExit(f"Unexpected guest result {marker}, see {log.name}")
                    if marker == "AUDIOOS_UNPLUG":
                        command(stream, "device_del", id="dac")
                    elif marker == "AUDIOOS_REPLUG":
                        command(stream, "device_add", **USB)
                if vm.wait() != 0 or expected:
                    raise SystemExit(f"Boot {number} failed or timed out, see {log.name}")
            finally:
                timer.cancel()
                if vm.poll() is None:
                    vm.kill()
        summary = f"Boot {number} passed in {time.monotonic() - started:.1f}s"
        print(summary, flush=True)
        print(summary, file=log)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--boots", type=int, choices=[1, 3], default=1)
    options = cli.parse_args()
    subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=OUT, check=True)
    subprocess.run(["qemu-system-aarch64", "--version"], check=True)
    for i in range(1, options.boots + 1):
        parent, child = socket.socketpair()
        with parent, child, parent.makefile("rwb") as stream:
            parent.settimeout(15)
            boot(i, stream, child)
