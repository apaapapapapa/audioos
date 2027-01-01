#!/usr/bin/env bash
# Stage just the V7 runtime and its test code in a new directory.
set -euo pipefail
cd "$(dirname "$0")/../.."
dest=${1:?supply an unused kit directory}
mkdir "$dest"
cp --parents target/v7/host/usr/bin/audioos-host target/v7/alsa/libasound_module_pcm_audioosv5.so \
    scripts/v5/run.py scripts/v7/{run_v7,metrics}.py "$dest/"
cp scripts/v7/README.md "$dest/"
cd "$dest"
python3 - <<'PY'
import hashlib, json, os, platform
from pathlib import Path
files = {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
         for p in sorted(Path(".").rglob("*")) if p.is_file()}
build = dict(commit=os.environ.get("GITHUB_SHA"), machine=platform.machine(), sha256=files)
Path("build-v7.json").write_text(json.dumps(build, indent=2) + "\n")
print(json.dumps(build))
PY
