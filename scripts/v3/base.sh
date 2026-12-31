#!/usr/bin/env bash
# Build a fresh QEMU system. Only the hash-checked downloads are reusable.
set -euo pipefail
cd "$(dirname "$0")/../.."
export AUDIOOS_V3="$PWD/scripts/v3"
version=2026.11
digest=55ca95e9c864403ebd87e346110a68d8c079644e9922cd886872674e4797d616
out=$PWD/target/v3
export BR2_DL_DIR=${BR2_DL_DIR:-"$out/downloads"}
mkdir -p "$out" "$BR2_DL_DIR"
mkdir "$out/base"
work=$(mktemp -d "$out/build.XXXXXXXX")
src=$work/buildroot-$version
archive=$BR2_DL_DIR/buildroot-$version.tar.xz
if [[ ! -f $archive ]]; then
  curl -fsSL --retry 3 "https://buildroot.org/downloads/buildroot-$version.tar.xz" -o "$work/source"
  echo "$digest  $work/source" | sha256sum -c -
  mv "$work/source" "$archive"
fi
echo "$digest  $archive" | sha256sum -c -
tar -xJf "$archive" -C "$work"
make -C "$src" O="$work/output" BR2_DEFCONFIG="$AUDIOOS_V3/audioos_defconfig" defconfig
make -C "$src" O="$work/output" BR2_JLEVEL="${JOBS:-$(nproc)}" all
kernel=$work/output/build/linux-6.18.7/.config
for builtin in SND_USB_AUDIO USB_XHCI_PCI VIRTIO_BLK HW_RANDOM_VIRTIO EXT4_FS; do
  grep -Fx "CONFIG_$builtin=y" "$kernel"
done
cp "$kernel" "$out/base/linux.config"
cp "$work/output/.config" "$out/base/buildroot.config"
cp "$work/output/images/"{Image,rootfs.tar} "$out/base/"
(
  cd "$out/base"
  sha256sum Image rootfs.tar linux.config buildroot.config | tee SHA256SUMS
)
rm -rf -- "$work"
