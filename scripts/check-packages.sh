#!/usr/bin/env bash
# Check the dependency graph, then exercise the contents of all three Linux archives.
set -euo pipefail
cd "$(dirname "$0")/.."

runtime_tree() {
  cargo tree --locked --package "$1" --edges normal --prefix none
}

host_tree=$(runtime_tree audioos-host)
if grep -q '^audioos-target ' <<< "$host_tree"; then
  echo "The Host must not link the Target" >&2
  exit 1
fi

engine_tree=$(runtime_tree audioos-playback-engine)
[[ "$engine_tree" != *$'\n'* ]] || {
  echo "The engine must stay device-independent" >&2; exit 1
}

# Only the PCM library and its ALSA dependencies belong on the Target.
target_tree=$(runtime_tree audioos-target)
if grep -Ev '^(audioos-target|audioos-audio-output|alsa|alsa-sys|libc|bitflags|cfg-if) ' <<< "$target_tree"; then
  echo "Unexpected Target dependency" >&2
  exit 1
fi

work=$(mktemp -d)
# shellcheck disable=SC2329 # Called by the trap.
cleanup() {
  if [[ -n ${receiver_pid:-} ]]; then
    kill "$receiver_pid" 2> /dev/null || true
    wait "$receiver_pid" 2> /dev/null || true
  fi
  rm -rf -- "$work"
}
trap cleanup EXIT

triple=$(rustc -vV | sed -n 's/^host: //p')
for variant in host target host-only; do
  role=${variant%-only}
  bash scripts/package-os.sh "$variant" "$triple"
  root="$work/$variant"
  mkdir "$root"
  tar -xzf "${CARGO_TARGET_DIR:-target}/os/$variant-os-$triple.tar.gz" -C "$root"
  test -x "$root/usr/bin/audioos-$role"
  test -f "$root/etc/audioos/$role.env.example"
  test -f "$root/usr/lib/systemd/system/audioos-$role.service"
  systemd-analyze verify --root="$root" --recursive-errors=no "audioos-$role.service"
done
test ! -e "$work/host/usr/bin/audioos-target"
test ! -e "$work/target/usr/bin/audioos-host"

deps=$(readelf -d "$work/host-only/usr/bin/audioos-host")
if grep -q libasound <<< "$deps"; then
  echo "Host-only build must not depend on ALSA" >&2
  exit 1
fi
# shellcheck disable=SC2046 # Separate compiler arguments.
cc -std=c11 -O2 -Wall -Wextra -Werror -fPIC -DPIC -DAUDIOOS_TEST_GAPLESS -shared \
  scripts/v5/clock.c $(pkg-config --cflags --libs alsa) -o "$work/libasound_module_pcm_audioosv5.so"
python3 scripts/check-playback.py "$work/host/usr/bin/audioos-host" \
  "$work/target/usr/bin/audioos-target" "$work/host-only/usr/bin/audioos-host" "$work"
if [[ ${GITHUB_ACTIONS:-} == true ]]; then
  echo '::group::P0 per-cycle RSS, PCM bytes, descriptors and clocked output'
  cat target/p0/swaps.jsonl target/p0/gapless.jsonl
  echo '::endgroup::'
fi
python3 -B scripts/check-v7-all.py
bash scripts/p1/build.sh
python3 -B scripts/p1/test_p1.py
python3 -B scripts/p1/test_placement.py
python3 -I -B scripts/p1/irq.py show
if python3 -c 'import os, sys; sys.exit(len(os.sched_getaffinity(0)) < 2)'; then
  python3 -B scripts/p1/bench.py affinity --quick --out "$work/affinity"
  python3 -B scripts/p1/test_p1.py "$work/affinity.zip"
fi
python3 -B scripts/p1/bench.py io --out "$work/io"
python3 -B scripts/p1/bench.py smoke --out "$work/smoke"
python3 -B scripts/p1/bench.py pure --quick --out "$work/pair"
python3 -B scripts/p1/test_p1.py "$work/io.zip" "$work/smoke.zip" "$work/pair.zip"

env -u AUDIOOS_DEVICE -u AUDIOOS_LISTEN "$work/target/usr/bin/audioos-target" > "$work/receiver.log" &
receiver_pid=$!
for _ in {1..50}; do
  kill -0 "$receiver_pid" || exit 1
  if [[ -s "$work/receiver.log" ]]; then
    "$work/host/usr/bin/audioos-host" --probe-target
    exit 0
  fi
  sleep 0.1
done
echo "Target did not start" >&2
exit 1
