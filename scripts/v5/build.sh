#!/usr/bin/env bash
# Build a regular standalone Host. Load the clocked ALSA module only in the test child.
set -euo pipefail
cd "$(dirname "$0")/../.."
triple=$(rustc -vV | sed -n 's/^host: //p')
bash scripts/package-os.sh host "$triple"
mkdir -p target/v5/{host,alsa}
tar -xzf "${CARGO_TARGET_DIR:-target}/os/host-os-$triple.tar.gz" -C target/v5/host
# shellcheck disable=SC2046 # Separate compiler arguments.
cc -std=c11 -O2 -Wall -Wextra -Werror -fPIC -DPIC -shared scripts/v5/clock.c \
  $(pkg-config --cflags --libs alsa) -o target/v5/alsa/libasound_module_pcm_audioosv5.so
