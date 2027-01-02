#!/usr/bin/env bash
# The instrumented module is only loaded by the V7 process.
set -euo pipefail
cd "$(dirname "$0")/../.."
triple=$(rustc -vV | sed -n 's/^host: //p')
bash scripts/package-os.sh host "$triple"
mkdir -p target/v7/{host,alsa}
tar -xzf "${CARGO_TARGET_DIR:-target}/os/host-os-$triple.tar.gz" -C target/v7/host
# shellcheck disable=SC2046 # Separate compiler arguments.
cc -std=c11 -O2 -Wall -Wextra -Werror -fPIC -DPIC -shared scripts/v7/meter.c \
    -Wl,--wrap=snd_pcm_ioplug_create -Wl,-z,defs $(pkg-config --cflags --libs alsa) \
    -o target/v7/alsa/libasound_module_pcm_audioosv5.so
