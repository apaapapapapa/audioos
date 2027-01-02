#!/usr/bin/env bash
# Build the two role images from a verified Buildroot base and fresh Cargo output.
set -euo pipefail
cd "$(dirname "$0")/../.."
source scripts/versions.env
case "${1:-}" in
  baseline | candidate) release=$1 ;;
  *)
    echo "Usage: $0 baseline|candidate [Buildroot base directory]" >&2; exit 2
    ;;
esac
out=$PWD/target/v3
base=${2:-$out/base}
images=$out/$release
(cd "$base" && sha256sum -c SHA256SUMS)
mkdir -p "$out"
mkdir "$images"
work=$(mktemp -d "$out/assemble.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT

# Use the same cross-link inputs as V2. Only Buildroot libraries enter the guest.
mkdir "$work/sysroot" "$work/fixtures"
while read -r digest path; do
  case "${path##*/}" in
    libasound2-dev_*_arm64.deb | libasound2t64_*_arm64.deb) ;;
    *) continue ;;
  esac
  curl -fsSL --retry 2 --connect-timeout 15 --max-time 300 "https://deb.debian.org/debian/$path" -o "$work/alsa.deb" ||
    curl -fsSL --retry 2 --connect-timeout 15 --max-time 300 "https://snapshot.debian.org/archive/debian/$DEBIAN_SNAPSHOT/$path" -o "$work/alsa.deb"
  echo "$digest  $work/alsa.deb" | sha256sum -c -
  dpkg-deb -x "$work/alsa.deb" "$work/sysroot"
done < scripts/v2/packages.sha256
triple=aarch64-unknown-linux-gnu
export CARGO_TARGET_DIR=$work/cargo
export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_GNU_LINKER=aarch64-linux-gnu-gcc
export PKG_CONFIG_SYSROOT_DIR_aarch64_unknown_linux_gnu=$work/sysroot
export PKG_CONFIG_LIBDIR_aarch64_unknown_linux_gnu=$work/sysroot/usr/lib/aarch64-linux-gnu/pkgconfig
export PKG_CONFIG_PATH_aarch64_unknown_linux_gnu=$PKG_CONFIG_LIBDIR_aarch64_unknown_linux_gnu
cargo build --locked --release --target "$triple" -p audioos-audio-output --example v3-check --no-default-features
python3 - "$work/fixtures" << 'PY'
import runpy
import sys
from pathlib import Path

directory = Path(sys.argv[1])
paths, frames, _ = runpy.run_path("scripts/check-playback.py")["fixtures"](directory)
(directory / "playlist.txt").write_text("".join(f"{p.name}\n" for p in paths))
for path, pcm in zip(paths, frames, strict=True):
    path.with_suffix(".pcm").write_bytes(pcm)
PY
cp "$base"/{Image,linux.config,buildroot.config} "$images/"
for role in host target; do
  bash scripts/package-os.sh "$role" "$triple"
  FAKEROOTDONTTRYCHOWN=1 fakeroot bash scripts/v3/rootfs.sh "$base" "$work" "$images" "$release" "$role"
done
(cd "$images" && sha256sum Image host.ext4 target.ext4 linux.config buildroot.config | tee SHA256SUMS)
