#!/usr/bin/env bash
# Lint and check the format of Bash, GitHub Actions, Python and C. Cargo and `pnpm check` cover the rest.
# Run with: uv run --locked --group lint bash scripts/lint.sh [--fix]
set -euo pipefail
fix=0
case ${1:-} in
  '') ;;
  --fix) fix=1 ;;
  *)
    echo "Usage: $0 [--fix]" >&2
    exit 2
    ;;
esac
cd "$(dirname "$0")/.."
root=$PWD
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

names=() pids=()
start() {
  "${@:2}" > "$work/${#names[@]}" 2>&1 &
  names+=("$1")
  pids+=("$!")
}
# The frozen kit in scripts/v5-v7 is checked against SHA256SUMS instead.
files() { git ls-files --cached --others --exclude-standard -- "$@" ':!scripts/v5-v7'; }
# Several folders have their own run.py, so check each one with the import paths it uses.
# shellcheck disable=SC2329 # Called through start.
types() {
  cd "$root/scripts/$1"
  MYPYPATH=$2 mypy --config-file "$root/pyproject.toml" --cache-dir "$root/target/mypy/$1" ./*.py
}

mapfile -t shell < <(files '*.sh' scripts/v2/init)
mapfile -t sources < <(files '*.c')
if ((fix)); then
  ruff check --fix --exit-zero --quiet
  ruff format --quiet
  shfmt -w "${shell[@]}"
  clang-format -i "${sources[@]}"
fi

start "ruff format" ruff format --diff
start shfmt shfmt -d "${shell[@]}"
start clang-format clang-format --dry-run --Werror "${sources[@]}"
start shellcheck shellcheck -x "${shell[@]}"
start actionlint actionlint
start ruff ruff check
start "mypy scripts" types . v5-v7
start "mypy p1" types p1 ../v7:../v5:../v5-v7
start "mypy v2" types v2 ""
start "mypy v3" types v3 ""
start "mypy v4" types v4 ""
start "mypy v5" types v5 ""
start "mypy v5-kit" types v5-kit ""
start "mypy v6" types v6 ../v4:../v5
start "mypy v7" types v7 ../v5

# Check every C file as built by default and with all optional test code enabled.
alsa=$(pkg-config --cflags alsa)
read -ra cflags <<< "-std=c11 -Wall -Wextra -DPIC $alsa"
mapfile -t options < <(sed -nE 's/^#ifdef (AUDIOOS_[A-Z0-9_]+)$/-D\1/p' "${sources[@]}" | sort -u)
for source in "${sources[@]}"; do
  start "clang-tidy $source" clang-tidy --quiet "$source" -- "${cflags[@]}"
  start "clang-tidy $source ${options[*]}" clang-tidy --quiet "$source" -- "${cflags[@]}" "${options[@]}"
done

failed=0
for i in "${!names[@]}"; do
  if wait "${pids[i]}"; then
    echo "ok    ${names[i]}"
  else
    failed=1
    echo "FAIL  ${names[i]}"
    cat "$work/$i"
  fi
done
exit "$failed"
