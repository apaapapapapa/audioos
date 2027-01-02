#!/usr/bin/env bash
# Called inside fakeroot for one fresh ext4 filesystem. No mounts or chroot.
set -euo pipefail
base=$1
work=$2
images=$3
release=$4
role=$5
root=$work/$role
case "$release" in
  baseline) card=V3A ;;
  candidate) card=V3B ;;
  *) exit 2 ;;
esac
mkdir "$root"
tar --numeric-owner -xf "$base/rootfs.tar" -C "$root"
tar -xzf "$CARGO_TARGET_DIR/os/$role-os-aarch64-unknown-linux-gnu.tar.gz" -C "$root"
install -m 755 "$CARGO_TARGET_DIR/aarch64-unknown-linux-gnu/release/examples/v3-check" \
  "$root/usr/bin/audioos-v3-check"
mkdir -p "$root/srv/audioos"
cp "$work/fixtures/"*.pcm "$root/srv/audioos/"
if [[ $role == host ]]; then
  cp "$work/fixtures/"{*.wav,playlist.txt} "$root/srv/audioos/"
  other=target
else
  other=host
fi
test ! -e "$root/usr/bin/audioos-$other"
test ! -e "$root/usr/lib/systemd/system/audioos-$other.service"
test -x "$root/usr/bin/audioos-$role"
test -f "$root/usr/lib/systemd/system/audioos-$role.service"

# The releases use different card names. A stale configuration must fail to open.
etc=$root/etc/audioos
echo "$release $role" > "$etc/image-id"
cp "scripts/v3/$role.env" "$etc/$role.env"
printf 'AUDIOOS_DEVICE=hw:%s,0\nALSA_CONFIG_PATH=/etc/audioos/alsa.conf\n' "$card" >> "$etc/$role.env"
cat > "$etc/alsa.conf" << EOF_ALSA
pcm.$card { type null }
pcm.hw {
    @args [ CARD DEV ]
    @args.CARD { type string }
    @args.DEV { type integer }
    type file
    slave.pcm \$CARD
    file "/run/audioos-v3/%r-%f-%c.raw"
    format "raw"
}
EOF_ALSA

units=$root/etc/systemd/system
mkdir -p "$units/audioos-$role.service.d" "$units/multi-user.target.wants" "$root/etc/systemd/system-preset"
printf '[Service]\nRuntimeDirectory=audioos-v3\n' > "$units/audioos-$role.service.d/capture.conf"
install -m 644 scripts/v3/audioos-v3@.service "$root/usr/lib/systemd/system/"
for unit in "audioos-$role.service" "audioos-v3@$role.service"; do
  echo "enable $unit" >> "$root/etc/systemd/system-preset/00-audioos.preset"
  ln -s "/usr/lib/systemd/system/${unit/@$role/@}" "$units/multi-user.target.wants/$unit"
done
mkfs.ext4 -q -F -L "$card-$role" -d "$root" "$images/$role.ext4" 128M
