#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
triple=$(rustc -vV | sed -n 's/^host: //p')
for role in host-only target; do
  bash scripts/package-os.sh "$role" "$triple"
  mkdir -p "target/v4/$role"
  tar -xzf "${CARGO_TARGET_DIR:-target}/os/$role-os-$triple.tar.gz" -C "target/v4/$role"
done
