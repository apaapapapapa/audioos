#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
bash scripts/v7/build.sh
mkdir -p target/p1
cc -std=c11 -O2 -Wall -Wextra -Werror -fPIC -shared scripts/p1/counters.c -o target/p1/counters.so
