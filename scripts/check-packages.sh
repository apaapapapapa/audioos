#!/usr/bin/env bash
# Check the dependency graph, then exercise the actual contents of the two Linux archives.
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

# The current receiver and silent engine are std-only. Review this when adding codecs or drivers.
for package in audioos-target audioos-playback-engine; do
  tree=$(runtime_tree "$package")
  if [[ "$tree" == *$'\n'* ]]; then
    echo "Unexpected runtime dependencies in $package" >&2
    echo "$tree" >&2
    exit 1
  fi
done

work=$(mktemp -d)
cleanup() {
  if [[ -n ${receiver_pid:-} ]]; then
    kill "$receiver_pid" 2>/dev/null || true
    wait "$receiver_pid" 2>/dev/null || true
  fi
  rm -rf -- "$work"
}
trap cleanup EXIT

triple=$(rustc -vV | sed -n 's/^host: //p')
for role in host target; do
  bash scripts/package-os.sh "$role" "$triple"
  root="$work/$role"
  mkdir "$root"
  tar -xzf "${CARGO_TARGET_DIR:-target}/os/$role-os-$triple.tar.gz" -C "$root"
  test -x "$root/usr/bin/audioos-$role"
  test -f "$root/usr/lib/systemd/system/audioos-$role.service"
  systemd-analyze verify --root="$root" --recursive-errors=no "audioos-$role.service"
done
test ! -e "$work/host/usr/bin/audioos-target"
test ! -e "$work/target/usr/bin/audioos-host"

"$work/target/usr/bin/audioos-target" > "$work/receiver.log" &
receiver_pid=$!
for attempt in {1..50}; do
  kill -0 "$receiver_pid" || exit 1
  if [[ -s "$work/receiver.log" ]]; then
    "$work/host/usr/bin/audioos-host" --probe-target
    exit 0
  fi
  sleep 0.1
done
echo "Target did not start" >&2
exit 1
