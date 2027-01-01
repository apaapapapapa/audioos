"""Installation-free Linux launcher for the original CI distributions."""
import ctypes
import hashlib
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
RESULTS = BASE / "results"
PACKAGES = {
    "v5-kit-X64.zip": {
        "sha": "c3d7a957b57932e0d0ce80d8a3d5e7f609be3270077ebc2b1b2d91ee648ad862",
        "run": 52987918683,
        "artifact": 18339192302,
        "commit": "077424b30359ae31ecaa6e0d709fce3abb9f1ba3"
    },
    "v5-kit-ARM64.zip": {
        "sha": "b4d8840d7ec5e06829d1c616047acd31e6175df356ebf0d0c91f3e11039568de",
        "run": 52987918683,
        "artifact": 18337729743,
        "commit": "077424b30359ae31ecaa6e0d709fce3abb9f1ba3"
    },
    "v7-kit-X64.zip": {
        "sha": "aa9ae751dc034fb389151a16c2ecb9e98e586fd57eb7a12d706b76f01e085fa9",
        "run": 53092692724,
        "artifact": 18382752456,
        "commit": "fa7c50a935c9bfc56ac2ef873812265c1e7a7ea7"
    },
    "v7-kit-ARM64.zip": {
        "sha": "cda7ce8e8dba1905106c9fb9aa070a88ce3d0b997bcbef43b214ceac0e6adb04",
        "run": 53092692724,
        "artifact": 18382173406,
        "commit": "fa7c50a935c9bfc56ac2ef873812265c1e7a7ea7"
    }
}
ARCH = {"x86_64": "X64", "aarch64": "ARM64"}
FORMATS = [(44100, 16), (48000, 16), (96000, 24), (192000, 24)]
NS = 1_000_000_000


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure(test, detail):
    if not test:
        raise RuntimeError(str(detail))


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def port_free():
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", 8787))
        except OSError as exc:
            raise RuntimeError("TCP 8787 が使用中です。別のHostや試験を終了してから再実行してください。") from exc


def identify():
    if "microsoft" in platform.release().lower() or os.getenv("WSL_DISTRO_NAME"):
        return "WSL"
    if shutil.which("systemd-detect-virt"):
        p = subprocess.run(["systemd-detect-virt"], capture_output=True, text=True, timeout=5)
        if p.stdout.strip() and p.stdout.strip() != "none":
            return p.stdout.strip()
    if "hypervisor" in Path("/proc/cpuinfo").read_text(errors="replace"):
        return "hypervisor"
    if Path("/.dockerenv").exists() or Path("/run/.containerenv").exists():
        return "container"
    return "未検出（物理機かは手元で確認）"


def hostpath(directory, v):
    return directory / f"target/v{v}/host/usr/bin/audioos-host"


def pluginpath(directory, v):
    return directory / f"target/v{v}/alsa/libasound_module_pcm_audioosv5.so"


def unpack(root, arch):
    info = {}
    for v in (5, 7):
        filename = f"v{v}-kit-{ARCH[arch]}.zip"
        src = BASE / "packages" / filename
        item = PACKAGES[filename]
        ensure(sha(src) == item["sha"], f"{filename} のSHA-256不一致。元のZIPを再展開してください。")
        folder = root / f"v{v}"
        folder.mkdir()
        with zipfile.ZipFile(src) as z:
            z.extractall(folder)
        build = read(folder / ("build.json" if v == 5 else "build-v7.json"))
        ensure(build["machine"] == arch and build["commit"] == item["commit"], "異なるビルド")
        for p, digest in build["sha256"].items():
            ensure(sha(folder / p) == digest, f"試験キットの内容不一致 {p}")
        binary, plugin = hostpath(folder, v), pluginpath(folder, v)
        binary.chmod(0o700)
        ensure(os.access(binary, os.X_OK), "実行権限がありません。Linuxのホーム配下に再展開してください。")
        info[str(v)] = dict(filename=filename, **item, host=sha(binary), plugin=sha(plugin))
    return info


def preflight(tmp, check_port=True):
    ensure(sys.version_info >= (3, 10), "Python 3.10以降が必要です。")
    ensure(platform.system() == "Linux" and platform.machine() in ARCH and sys.byteorder == "little",
           "x86-64 または ARM64 の64 bit Linuxで実行してください。")
    ensure(ctypes.sizeof(ctypes.c_void_p) == 8, "64 bit Pythonが必要です。")
    try:
        ctypes.CDLL("libasound.so.2")
    except OSError as exc:
        raise RuntimeError("libasound.so.2 がありません。Ubuntu 24.04 では libasound2t64 を確認してください。") from exc
    for name in ("self/io", "self/status", "self/net/dev", "stat", "meminfo"):
        with open("/proc/" + name) as f:
            ensure(f.readline(), "/proc/" + name)
    if check_port:
        port_free()
    ram = int(next(l.split()[1] for l in Path("/proc/meminfo").read_text().splitlines()
                   if l.startswith("MemAvailable:"))) // 1024
    disk = shutil.disk_usage(tmp).free // 1048576
    ensure(disk >= 1024, "展開先に1 GiB以上の空き容量を確保してください。")
    arch = platform.machine()
    builds = unpack(tmp, arch)
    for n in (5, 7):
        d = tmp / f"v{n}"
        try:
            ctypes.CDLL(str(pluginpath(d, n)))
        except OSError as e:
            raise RuntimeError(f"V{n} 仮想ALSAモジュールをロードできません。{e}") from e
        if shutil.which("ldd"):
            p = subprocess.run(["ldd", str(hostpath(d, n))], capture_output=True, text=True, timeout=10)
            ensure(p.returncode == 0 and "not found" not in p.stdout + p.stderr,
                   f"V{n} の依存ライブラリ不足。Ubuntu 24.04の64 bit環境を確認してください。")
    env = dict(utc=stamp(), system=platform.system(), kernel=platform.release(), architecture=arch,
               python=platform.python_version(), virtualization=identify(), cpus=sorted(os.sched_getaffinity(0)),
               free_MiB=disk, available_MiB=ram, tick_hz=os.sysconf("SC_CLK_TCK"), builds=builds)
    print(f"Linux {env['kernel']} / {arch} / Python {env['python']} / 仮想環境 {env['virtualization']}")
    print(f"使用可能メモリ {ram} MiB / ディスク空き {disk} MiB / 実行ファイルと仮想ALSAを照合済み")
    if ram < 1024:
        print("注意　空きメモリが1 GiB未満です。他の処理を終了してからの実行を推奨します。")
    if env["virtualization"][:3] != "未検出":
        print("注意　仮想環境での結果として記録します。ネイティブLinuxの成績とは区別してください。")
    return env
