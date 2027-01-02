#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
bash scripts/v7/build.sh
mkdir -p target/p1
cc -std=c11 -O2 -Wall -Wextra -Werror -fPIC -shared scripts/p1/counters.c -o target/p1/counters.so
python3 -B - << 'PY'
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

def revision(*args):
    if shutil.which("git"):
        git = subprocess.run(["git", *args], text=True, capture_output=True)
        if git.returncode == 0:
            return git.stdout.strip()
    return None

paths = ["target/v7/host/usr/bin/audioos-host", "target/v7/alsa/libasound_module_pcm_audioosv5.so",
         "target/p1/counters.so"]
hashes = {k:hashlib.sha256(Path(k).read_bytes()).hexdigest() for k in paths}
status = revision("status", "--porcelain")
data = dict(commit=revision("rev-parse", "HEAD"), dirty=None if status is None else bool(status), sha256=hashes)
Path("target/p1/build.json").write_text(json.dumps(data, indent=2)+"\n")
PY
