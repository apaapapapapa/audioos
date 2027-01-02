#!/usr/bin/env bash
# Stage one Linux user-space overlay. Never installs files on the build machine.
set -euo pipefail
cd "$(dirname "$0")/.."

features=()
case "${1:-}" in
  host | target) role=$1 ;;
  host-only)
    role=host
    features=(--no-default-features)
    ;;
  *)
    echo "Usage: $0 host|host-only|target [Rust Linux target triple]" >&2; exit 2
    ;;
esac

triple=${2:-${CARGO_BUILD_TARGET:-$(rustc -vV | sed -n 's/^host: //p')}}
if [[ ! "$triple" =~ ^[a-zA-Z0-9_.-]+-linux-[a-zA-Z0-9_.-]+$ || $# -gt 2 ]]; then
  echo "Expected a Linux target triple, got '$triple'." >&2
  exit 2
fi

name="audioos-$role"
target_dir=${CARGO_TARGET_DIR:-target}
out="$target_dir/os"
archive="$1-os-$triple.tar.gz"
cargo build --locked --release --target "$triple" --target-dir "$target_dir" -p "$name" "${features[@]}"

mkdir -p "$out"
work=$(mktemp -d "$out/.$role.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/root"
cp -R "$role-os/overlay/." "$work/root/"
if [[ $1 == host-only ]]; then
  sed -i '/^SupplementaryGroups=audio$/d' "$work/root/usr/lib/systemd/system/audioos-host.service"
fi
install -D -m 0755 "$target_dir/$triple/release/$name" "$work/root/usr/bin/$name"
tar --sort=name --numeric-owner --owner=0 --group=0 --mtime=@0 \
  -C "$work/root" -cf - . | gzip -n > "$work/$archive"
mv -f "$work/$archive" "$out/$archive"
echo "$out/$archive"
