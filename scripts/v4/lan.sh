#!/usr/bin/env bash
# Only the two disposable namespaces have an audio0 link. Never change a host qdisc.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ $UID != 0 ]] || {
  echo "Run as an ordinary user with passwordless sudo." >&2; exit 2
}
host="aos-h-$$"
target="aos-t-$$"
created=()
cleanup() {
  for ns in "${created[@]}"; do
    sudo -n ip netns del "$ns"
  done
}
trap cleanup EXIT
for ns in "$host" "$target"; do
  sudo -n ip netns add "$ns"
  created+=("$ns")
  sudo -n ip -n "$ns" link set lo up
done
sudo -n ip -n "$host" link add audio0 type veth peer name sink0 netns "$target"
sudo -n ip -n "$host" addr add 192.0.2.1/30 dev audio0
sudo -n ip -n "$target" addr add 192.0.2.2/30 dev sink0
sudo -n ip -n "$host" link set audio0 up
sudo -n ip -n "$target" link set sink0 up
for ns in "$host" "$target"; do
  sudo -n ip -n "$ns" -br addr
done
sudo -n ip netns exec "$host" setpriv --reuid="$UID" --regid="$(id -g)" --init-groups \
  env HOME="$HOME" PATH="$PATH" V4_TARGET_NS="$target" V4_CHROMIUM="${V4_CHROMIUM:-}" NO_PROXY=127.0.0.1,localhost \
  python3 -Bu "$@"
