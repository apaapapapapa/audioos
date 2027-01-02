#!/usr/bin/env bash
# Build a fresh QEMU system. Only the hash-checked downloads are reusable.
set -euo pipefail
cd "$(dirname "$0")/../.."
source scripts/versions.env
export AUDIOOS_V3="$PWD/scripts/v3"
out=$PWD/target/v3
export BR2_DL_DIR=${BR2_DL_DIR:-"$out/downloads"}
mkdir -p "$out" "$BR2_DL_DIR"
mkdir "$out/base"
work=$(mktemp -d "$out/build.XXXXXXXX")
src=$work/buildroot-$BUILDROOT_VERSION
archive=$BR2_DL_DIR/buildroot-$BUILDROOT_VERSION.tar.xz
if [[ ! -f $archive ]]; then
  curl -fsSL --retry 3 "https://buildroot.org/downloads/buildroot-$BUILDROOT_VERSION.tar.xz" -o "$work/source"
  echo "$BUILDROOT_SHA256  $work/source" | sha256sum -c -
  mv "$work/source" "$archive"
fi
echo "$BUILDROOT_SHA256  $archive" | sha256sum -c -
tar -xJf "$archive" -C "$work"
# Buildroot knows only its own default kernel, so supply the hash for ours.
mkdir -p "$out/patches/linux"
echo "sha256  $LINUX_SHA256  linux-$LINUX_VERSION.tar.xz" > "$out/patches/linux/linux.hash"
{
  cat "$AUDIOOS_V3/audioos_defconfig"
  echo "BR2_GLOBAL_PATCH_DIR=\"board/qemu/patches $out/patches\""
  echo "BR2_LINUX_KERNEL_CUSTOM_VERSION_VALUE=\"$LINUX_VERSION\""
} > "$out/audioos_defconfig"
make -C "$src" O="$work/output" BR2_DEFCONFIG="$out/audioos_defconfig" defconfig
make -C "$src" O="$work/output" BR2_JLEVEL="${JOBS:-$(nproc)}" all
kernel=$work/output/build/linux-$LINUX_VERSION/.config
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
