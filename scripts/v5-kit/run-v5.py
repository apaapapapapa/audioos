"""Run the packaged V5 trial in a new directory. No system install or live DAC."""

import argparse
import hashlib
import json
import platform
import stat
import subprocess
import sys
import time
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parent
HOST = "target/v5/host/usr/bin/audioos-host"
SINK = "target/v5/alsa/libasound_module_pcm_audioosv5.so"


def check(ok, why):
    if not ok:
        raise SystemExit(why)


def digest(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--buffer-ms", type=int, choices=[80, 500], default=80)
    parser.add_argument("--smoke", action="store_true", help="4 seconds only, never an endurance pass")
    args = parser.parse_args()

    check(sys.version_info >= (3, 10), "Python 3.10+ required")
    check(platform.system() == "Linux", "Use Linux with ALSA and /proc")
    manifest = json.loads((ROOT / "build.json").read_text())
    check(manifest["machine"] == platform.machine(), "Use the kit matching your CPU")
    for path in (HOST, SINK, "scripts/v5/run.py", "run-v5.py"):
        check(digest(path) == manifest["sha256"][path], f"Kit file changed: {path}")
    # ZIP extraction may have discarded the executable bit.
    binary = ROOT / HOST
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)

    case = "smoke" if args.smoke else "endurance"
    key = f"v5-{case}-{args.buffer_ms}ms-{time.time_ns()}"
    work = ROOT / key
    cmd = [
        sys.executable,
        "-B",
        str(ROOT / "scripts/v5/run.py"),
        case,
        "--buffer-ms",
        str(args.buffer_ms),
        "--out",
        str(work),
    ]
    if case == "endurance":
        cmd.append("--stop-on-underrun")
    trial = subprocess.run(cmd, cwd=ROOT, check=False)
    archive = ROOT / (key + ".zip")
    with ZipFile(archive, "x", compression=ZIP_DEFLATED, compresslevel=1) as z:
        z.write(ROOT / "build.json", "build.json")
        for path in (
            "summary.json",
            "1A/progress.json",
            "1A/events.txt",
            "1A/host.log",
            "1A/times.bin",
            "1A/result.json",
        ):
            if (work / path).is_file():
                z.write(work / path, path)
    print(f"V5 {case} evidence: {archive}")
    check(trial.returncode == 0, "Trial failed or incomplete. See the evidence archive.")
    summary = json.loads((work / "summary.json").read_text())
    check(
        summary["case"] == case and summary["result"] == "PASS" and len(summary["trials"]) == 1, "Invalid trial summary"
    )
    result = summary["trials"][0]
    check(
        result["host_sha256"] == manifest["sha256"][HOST]
        and result["plugin_sha256"] == manifest["sha256"][SINK]
        and result["buffer_ms"] == args.buffer_ms,
        "Trial configuration drift",
    )
    if case == "endurance":
        check(
            result["wall_s"] >= 28800
            and result["monotonic_s"] >= 28800
            and result["tracks"] == 240
            and result["frames"] == 2736720000
            and result["samples"] == 1439760
            and result["rate_changes"] == 239
            and result["shortages"] == result["pcm_mismatches"] == result["unexpected_stops"] == 0
            and result["min_buffer_ns"] > 0,
            "Missing 8-hour evidence",
        )
        print("V5 endurance: PASS")
    else:
        print("V5 smoke only: 4 seconds. Endurance remains untested.")


if __name__ == "__main__":
    main()
