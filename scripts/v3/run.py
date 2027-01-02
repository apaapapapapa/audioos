"""Verify saved A, candidate B and rollback to the very same A in six cold boots."""

import hashlib
import re
import subprocess
import time
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "target/v3"
FILES = ("Image", "host.ext4", "target.ext4", "linux.config", "buildroot.config")
# Terminal control sequences that systemd and agetty write to the console: a string
# ended by ST or BEL (DCS, OSC), a CSI sequence, or a single character such as ESC 7.
ESCAPES = re.compile(r"\x1b(?:[P\]][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~]|[0-9=>@-Z\\^_])")
PCM = ("44100 S16_LE", "48000 S16_LE", "96000 S24_3LE", "192000 S24_3LE", "192000 S32_LE")


def verify(folder, original=None):
    # Recompute a fixed file list: a truncated manifest cannot exclude a role.
    hashes = {}
    for name in FILES:
        hasher = hashlib.sha256()
        with (folder / name).open("rb") as f:
            while chunk := f.read(1024 * 1024):
                hasher.update(chunk)
        hashes[name] = hasher.hexdigest()
    expected = "".join(f"{digest}  {name}\n" for name, digest in hashes.items())
    if (folder / "SHA256SUMS").read_text() != expected or (original and hashes != original):
        raise ValueError(f"Image integrity check failed in {folder}")
    return hashes


def check_serial(serial, release, role):
    required = [
        f"V3_BOOT {release} {role} systemd USB-Audio",
        *(f"V3_PCM {fmt} 2 32771 identical" for fmt in PCM),
        f"V3_PASS {release} {role}",
        f"V3_SERVICE {role} active restarts=0",
    ]
    # The serial getty can print its prompt and control sequences without a newline just
    # before a service marker. Drop the sequences, strip only that literal prompt, then
    # compare exactly.
    lines = (line.strip().removeprefix("audioos-v3 login: ") for line in ESCAPES.sub("", serial).splitlines())
    observed = [line for line in lines if line.startswith("V3_")]
    if observed != required or "Kernel panic" in serial:
        raise ValueError(f"Wrong boot, playback or service state for {release}/{role}: {observed}")


def boot(phase, release, role, hashes, logs):
    folder = OUT / release
    verify(folder, hashes)
    args = [
        "qemu-system-aarch64",
        "-machine",
        "virt",
        "-cpu",
        "cortex-a72",
        "-accel",
        "tcg,thread=single",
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
        "-kernel",
        "Image",
        "-append",
        "console=ttyAMA0 root=/dev/vda rootwait rw panic=1 quiet systemd.show_status=no",
        "-drive",
        f"if=none,id=disk,file={role}.ext4,format=raw,snapshot=on",
        "-device",
        "virtio-blk-pci,drive=disk",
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
    log = logs / f"{phase}-{role}.log"
    print(f"Boot {phase}/{role} from {release}: {hashes[role + '.ext4']}", flush=True)
    started = time.monotonic()
    with log.open("w") as f:
        print(f"phase={phase} image={release} role={role}", file=f)
        print(f"kernel={hashes['Image']} ext4={hashes[role + '.ext4']}", file=f)
        print(" ".join(args), file=f, flush=True)
        offset = f.tell()
        result = subprocess.run(
            args, cwd=folder, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=180, check=False
        )
    serial = log.read_bytes()[offset:].decode(errors="replace")
    print(serial, flush=True)
    result.check_returncode()
    check_serial(serial, release, role)
    verify(folder, hashes)
    summary = f"PASS {phase}/{role} {time.monotonic() - started:.1f}s"
    print(summary, flush=True)
    with log.open("a") as f:
        print(summary, file=f)


def main():
    logs = OUT / "logs"
    logs.mkdir(exist_ok=True)
    version = subprocess.check_output(["qemu-system-aarch64", "--version"], text=True)
    print(version)
    (logs / "qemu.txt").write_text(version)
    saved = {}
    for phase in ("baseline", "candidate", "rollback"):
        release = "baseline" if phase == "rollback" else phase
        if release not in saved:
            folder = OUT / release
            saved[release] = verify(folder)
            (logs / f"{release}.sha256").write_bytes((folder / "SHA256SUMS").read_bytes())
        if phase == "candidate":
            for name in ("host.ext4", "target.ext4"):
                if saved["baseline"][name] == saved["candidate"][name]:
                    raise ValueError(f"Candidate reused baseline {name}")
        for role in ("host", "target"):
            boot(phase, release, role, saved[release], logs)
    print("V3 passed: 6 cold boots, 30 exact PCM comparisons including rollback")


if __name__ == "__main__":
    main()
