#!/usr/bin/env bash
# Run as your normal user. Keep the test kit independent of the development tools.
set -euo pipefail

usage() {
  cat << 'HELP'
bash scripts/ubuntu.sh [test] [--control] [--dry-run]
bash scripts/ubuntu.sh dev [--vm] [--browser] [--network] [--lint] [--dry-run]

  test       V5–V7 配布物の照合と事前チェックのみ。長時間試験は開始しません。
  --control  Host を通さない対照試験用の C コンパイラを追加
  dev        Rust、Node.js、pnpm とプロジェクト依存を準備
  --vm       V2 / V3 の QEMU・Buildroot と ARM64 ターゲットを追加
  --browser  V4 / V6 の Playwright を uv で .venv に追加
  --network  V4 の音源切断試験用に SSHFS と SFTP を追加
  --lint     Bash・Python・C・GitHub Actions の静的解析と整形のツールを uv で .venv に追加
  --dry-run  予定を表示。インストール、ネットワーク接続、ファイル作成なし
HELP
}

fail() {
  printf 'AudioOS: %s\n' "$*" >&2; exit 2
}
mode='test'
case ${1:-} in
  dev | test)
    mode=$1; shift
    ;;
esac
dry=0 control=0 vm=0 browser=0 network=0 lint=0
for arg in "$@"; do
  case $arg in
    --dry-run) dry=1 ;;
    --control) control=1 ;;
    --vm) vm=1 ;;
    --browser) browser=1 ;;
    --network) network=1 ;;
    --lint) lint=1 ;;
    -h | --help)
      usage; exit 0
      ;;
    *)
      usage >&2
      fail "不明な引数 $arg"
      ;;
  esac
done
if [[ $mode == test ]]; then
  ((! vm && ! browser && ! network && ! lint)) || fail '--vm・--browser・--network・--lint は dev 用です。'
else
  ((! control)) || fail 'dev は C コンパイラを含みます。--control は test 用です。'
fi

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
root=$PWD
kit=scripts/v5-v7
local_dir=$root/.audioos
[[ -f $kit/start.py && -f $kit/SHA256SUMS ]] || fail '試験一式を含む AudioOS のフォルダーで使用してください。'
if ((! dry)); then
  ((EUID != 0)) || fail 'sudo を付けずに一般ユーザーで実行してください。'
  [[ -r /etc/os-release ]] || fail 'Ubuntu 24.04 以降が必要です。'
  . /etc/os-release
  if [[ ${ID:-} != ubuntu ]] || ! dpkg --compare-versions "${VERSION_ID:-0}" ge 24.04; then
    fail 'Ubuntu 24.04 以降が対象です。予定のみ確認するには --dry-run を使用してください。'
  fi
  case $(uname -m) in
    x86_64 | aarch64) ;;
    *) fail '64 bit の x86-64 / ARM64 に対応します。' ;;
  esac
  (cd "$kit" && sha256sum --check --quiet SHA256SUMS) || fail '試験一式の照合に失敗しました。再展開してください。'
fi

packages=(python3 libasound2t64)
if ((control)); then packages+=(build-essential); fi
if [[ $mode == dev ]]; then
  for file in Cargo.lock rust-toolchain.toml .node-version package.json pnpm-lock.yaml pyproject.toml uv.lock scripts/versions.env; do
    [[ -f $file ]] || fail "リポジトリの $file が必要です。"
  done
  source scripts/versions.env
  packages+=(git curl ca-certificates build-essential pkg-config libasound2-dev alsa-utils
    binutils libssl-dev iproute2 systemd xz-utils unzip)
  if ! command -v rustup > /dev/null; then
    if [[ -x ${CARGO_HOME:-$HOME/.cargo}/bin/rustup ]]; then
      export PATH="${CARGO_HOME:-$HOME/.cargo}/bin:$PATH"
    else
      packages+=(rustup)
    fi
  fi
  if ((vm)); then
    [[ $root != *[[:space:]]* ]] || fail '--vm には空白を含まないパスを使用してください。'
    packages+=(bc bison cmake cpio file flex gawk rsync wget fakeroot e2fsprogs kmod
      qemu-system-arm gcc-aarch64-linux-gnu libc6-dev-arm64-cross)
  fi
  if ((network)); then packages+=(sshfs openssh-sftp-server); fi
fi

missing=()
for package in "${packages[@]}"; do
  if [[ $(dpkg-query -W -f='${db:Status-Status}' "$package" 2> /dev/null || :) != installed ]]; then
    missing+=("$package")
  fi
done
echo "APT ($mode)  ${packages[*]}"
echo "未導入の直接依存  ${missing[*]:-なし}"
if ((dry)); then
  if [[ $mode == dev ]]; then
    echo "Rust  rustup + rust-toolchain.toml / cargo fetch --locked"
    echo "Node.js  $(< .node-version)  (必要なら Cargo 経由の fnm)"
    grep '"packageManager"' package.json
    echo "pnpm  必要ならローカル npm 経由 / pnpm install --frozen-lockfile"
    if ((vm)); then echo "rustup target add aarch64-unknown-linux-gnu"; fi
    if ((browser)); then
      grep -E 'playwright|required-version' pyproject.toml
      echo "uv  必要なら公式インストーラー経由 / uv sync --locked (Chrome がなければ Chromium と APT 依存も準備)"
    fi
    if ((lint)); then
      grep required-version pyproject.toml
      echo "uv  必要なら公式インストーラー経由 / uv sync --locked --group lint"
    fi
  else
    echo "SHA-256 + python3 $kit/start.py check"
  fi
  exit 0
fi
if ((${#missing[@]})); then
  command -v sudo > /dev/null || fail '不足した APT パッケージの追加には sudo が必要です。'
  sudo apt-get update
  sudo apt-get install --no-remove --no-install-recommends -y "${missing[@]}" ||
    fail 'APT が停止しました。パッケージの競合や Ubuntu の universe 設定を確認してください。'
fi

if [[ $mode == test ]]; then
  if ((control)); then command -v cc > /dev/null || fail 'cc が見つかりません。'; fi
  /usr/bin/python3 -B "$kit/start.py" check
  echo "次に  python3 $kit/start.py boot"
  exit 0
fi

# Read project pins *before* choosing the language managers. Do not change login profiles.
pins=$(/usr/bin/python3 - << 'PY'
import json, pathlib, re, tomllib
p = pathlib.Path
toolchain = tomllib.loads(p("rust-toolchain.toml").read_text())["toolchain"]
node = p(".node-version").read_text().strip().removeprefix("v")
pm = json.loads(p("package.json").read_text())["packageManager"]
uv = tomllib.loads(p("pyproject.toml").read_text())["tool"]["uv"]["required-version"]
if not re.fullmatch(r"\d+\.\d+\.\d+", node) or not re.fullmatch(r"pnpm@\d+\.\d+\.\d+", pm):
    raise SystemExit("Check .node-version and packageManager in package.json")
if not re.fullmatch(r"==\d+\.\d+\.\d+", uv):
    raise SystemExit("Check required-version in pyproject.toml")
print(node, pm[5:], uv[2:], toolchain["channel"], toolchain.get("profile", "minimal"), *toolchain.get("components", []))
PY
)
read -r node_pin pnpm_pin uv_pin channel profile components <<< "$pins"
export RUSTUP_TOOLCHAIN="$channel"
if ! rustup run "$channel" rustc --version > /dev/null 2>&1; then
  rustup toolchain install "$channel" --profile "$profile" --no-self-update
fi
if [[ -n $components ]]; then
  read -ra parts <<< "$components"
  rustup component add --toolchain "$channel" "${parts[@]}"
fi
if ((vm)); then rustup target add --toolchain "$channel" aarch64-unknown-linux-gnu; fi
rust_bin=$(dirname "$(rustup which --toolchain "$channel" cargo)")
local_bin=$local_dir/tools/bin
mkdir -p "$local_bin"
export PATH="$rust_bin:$local_bin:$PATH"
cargo fetch --locked

if [[ $(node -v 2> /dev/null || :) != "v$node_pin" ]] || ! command -v npm > /dev/null; then
  if ! command -v fnm > /dev/null; then
    cargo install --locked --root "$local_dir/tools" --version "=$FNM_VERSION" fnm
  fi
  export FNM_DIR="$local_dir/fnm"
  fnm install "$node_pin"
  node_path=$(fnm exec --using="$node_pin" -- node -p 'process.execPath')
  node_dir=$(dirname "$node_path")
  export PATH="$node_dir:$PATH"
fi
[[ $(node -v) == "v$node_pin" ]] || fail 'Node.js のバージョンが一致しません。'
node_bin=$(dirname "$(node -p 'process.execPath')")
pm_dir="$local_dir/pnpm/$pnpm_pin"
export PATH="$pm_dir/node_modules/.bin:$rust_bin:$node_bin:$PATH"
# Query the installed version outside the workspace to avoid automatic project switching.
pm_version() { (cd / && COREPACK_ENABLE_NETWORK=0 pnpm --version 2> /dev/null) || :; }
if [[ $(pm_version) != "$pnpm_pin" ]]; then
  npm install --prefix "$pm_dir" --no-save --no-package-lock --ignore-scripts --no-audit --no-fund "pnpm@$pnpm_pin"
  hash -r
fi
[[ $(pm_version) == "$pnpm_pin" ]] || fail 'pnpm のバージョンが一致しません。'
pnpm_bin=$(dirname "$(command -v pnpm)")
pnpm install --frozen-lockfile

env_path="$rust_bin:$pnpm_bin:$node_bin:$local_bin:$(dirname "$(command -v rustup)")"
venv=$root/.venv
if ((browser || lint)); then
  uv_version() { uv --version 2> /dev/null | cut -d ' ' -f 2; }
  if [[ $(uv_version || :) != "$uv_pin" ]]; then
    # The versioned installer checks the SHA-256 of the archive and leaves login profiles alone.
    curl -fsSL "https://astral.sh/uv/$uv_pin/install.sh" | env UV_UNMANAGED_INSTALL="$local_bin" sh
    hash -r
  fi
  [[ $(uv_version || :) == "$uv_pin" ]] || fail 'uv のバージョンが一致しません。'
  groups=()
  if ((lint)); then groups+=(--group lint); fi
  UV_PROJECT_ENVIRONMENT="$venv" uv sync --locked --python /usr/bin/python3 "${groups[@]}"
  env_path="$venv/bin:$env_path"
fi
chrome=
if ((browser)); then
  chrome=${V4_CHROMIUM:-$(command -v google-chrome || :)}
  if [[ -z $chrome ]]; then
    if ! "$venv/bin/python3" -c 'from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    p.chromium.launch().close()' 2> /dev/null; then
      "$venv/bin/python3" -m playwright install --with-deps chromium
    fi
  else
    [[ -x $chrome ]] || fail 'V4_CHROMIUM にはブラウザの実行ファイルを指定してください。'
  fi
  V4_CHROMIUM="$chrome" "$venv/bin/python3" -c 'import os
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    p.chromium.launch(executable_path=os.environ["V4_CHROMIUM"] or None).close()'
fi

tmp=$(mktemp "$local_dir/env.XXXXXXXX")
trap 'rm -f -- "$tmp"' EXIT
{
  echo '# Generated for this checkout. Use with Bash.'
  printf 'export RUSTUP_TOOLCHAIN=%q\n' "$channel"
  # shellcheck disable=SC2016 # Expanded when the file is sourced.
  printf 'export PATH=%q:"$PATH"\n' "$env_path"
  if ((browser)); then printf 'export V4_CHROMIUM=%q\n' "$chrome"; fi
} > "$tmp"
mv -f -- "$tmp" "$local_dir/env.sh"
rustc --version
cargo --version
node -v
pnpm --version
echo '準備完了。リポジトリ直下で source .audioos/env.sh を実行してください。'
