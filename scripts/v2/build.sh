#!/usr/bin/env bash
# Assemble a throwaway AArch64 test guest, without mounts, chroot or root.
set -euo pipefail
cd "$(dirname "$0")/../.."
source scripts/versions.env
export CARGO_TARGET_DIR=${CARGO_TARGET_DIR:-target}
out=$PWD/target/v2
mkdir -p "$out/debs"
work=$(mktemp -d "$out/build.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
root=$work/root
kernel=$work/kernel
mkdir -p "$root"/{dev,proc,sys,tmp,test,modules} "$kernel"

# The lock file comes from Debian's signed trixie index. Check cached files too.
while read -r digest path; do
  deb="$out/debs/${path##*/}"
  if [[ ! -f $deb ]] || ! echo "$digest  $deb" | sha256sum -c --status; then
    curl_args=(-fsSL --retry 2 --connect-timeout 15 --max-time 300 -o "$work/pkg.deb")
    curl "${curl_args[@]}" "https://deb.debian.org/debian/$path" ||
      curl "${curl_args[@]}" "https://snapshot.debian.org/archive/debian/$DEBIAN_SNAPSHOT/$path"
    if ! echo "$digest  $work/pkg.deb" | sha256sum --check --status; then
      echo "SHA-256 mismatch: $path" >&2
      exit 1
    fi
    mv "$work/pkg.deb" "$deb"
  fi
  case ${deb##*/} in
    linux-image-*) dpkg-deb -x "$deb" "$kernel" ;;
    *) dpkg-deb -x "$deb" "$root" ;;
  esac
done < scripts/v2/packages.sha256

triple=aarch64-unknown-linux-gnu
if [[ $(rustc -vV | sed -n 's/^host: //p') != "$triple" ]]; then
  export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_GNU_LINKER=${CARGO_TARGET_AARCH64_UNKNOWN_LINUX_GNU_LINKER:-aarch64-linux-gnu-gcc}
fi
export PKG_CONFIG_SYSROOT_DIR_aarch64_unknown_linux_gnu="$root"
export PKG_CONFIG_LIBDIR_aarch64_unknown_linux_gnu="$root/usr/lib/aarch64-linux-gnu/pkgconfig"
export PKG_CONFIG_PATH_aarch64_unknown_linux_gnu="$PKG_CONFIG_LIBDIR_aarch64_unknown_linux_gnu"
for role in host target host-only; do
  bash scripts/package-os.sh "$role" "$triple"
  mkdir "$root/test/$role"
  tar -xzf "$CARGO_TARGET_DIR/os/$role-os-$triple.tar.gz" -C "$root/test/$role"
  grep -q AArch64 <<< "$(readelf -h "$root/test/$role/usr/bin/audioos-${role%-only}")"
done

# The V1 run also needs the clocked ALSA output, built as in scripts/check-packages.sh.
mkdir "$root/test/plugins"
plugin=$root/test/plugins/libasound_module_pcm_audioosv5.so
"${CARGO_TARGET_AARCH64_UNKNOWN_LINUX_GNU_LINKER:-cc}" -std=c11 -O2 -Wall -Wextra -Werror -fPIC -DPIC \
  -DAUDIOOS_TEST_GAPLESS -shared -I"$root/usr/include" scripts/v5/clock.c \
  -L"$root/usr/lib/aarch64-linux-gnu" -lasound -o "$plugin"
grep -q AArch64 <<< "$(readelf -h "$plugin")"

# Resolve the USB controller and USB Audio dependencies against the guest kernel.
ln -s usr/lib "$kernel/lib"
image=("$kernel"/boot/vmlinuz-*)
release=${image[0]##*/vmlinuz-}
depmod -b "$kernel" "$release"
for module in virtio-rng xhci-pci snd-usb-audio; do
  modprobe -C /dev/null -d "$kernel" -S "$release" --show-depends "$module"
done | sed -n 's/^insmod //p' | sed 's/ *$//' | awk '!seen[$0]++' > "$work/modules"
while read -r module; do
  name=$(basename "$module" .xz)
  xz -dc "$module" > "$root/modules/$name"
  echo "/modules/$name" >> "$root/modules/order"
done < "$work/modules"

ln -s usr/bin "$root/bin"
ln -s usr/lib "$root/lib"
install -m 755 scripts/v2/init "$root/init"
cp scripts/check-playback.py "$root/test/check_playback.py"
cp scripts/v2/guest.py "$root/test/"
(
  cd "$root"
  find . -exec touch -h -d '@0' {} +
  find . -print0 | LC_ALL=C sort -z |
    cpio --null --quiet -o -H newc --reproducible --owner=0:0 | gzip -1n
) > "$work/initramfs.cpio.gz"
mv "${image[0]}" "$out/Image"
mv "$work/initramfs.cpio.gz" "$out/"
echo "Built Linux $release for QEMU virt"
(cd "$out" && sha256sum Image initramfs.cpio.gz > SHA256SUMS && cat SHA256SUMS)
