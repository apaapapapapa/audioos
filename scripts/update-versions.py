#!/usr/bin/env python3
"""Show or apply updates for the hash-checked versions in scripts/versions.env."""

import argparse
import hashlib
import http.client
import lzma
import re
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV = HERE / "versions.env"
DEBS = HERE / "v2/packages.sha256"
KEYRING = Path("/usr/share/keyrings/debian-archive-keyring.gpg")
BUILDROOT = "https://buildroot.org"
KERNEL = "https://cdn.kernel.org/pub/linux/kernel"
SNAPSHOT = "https://snapshot.debian.org/archive/debian"
SUITE = "dists/trixie"
# Downloaded text ends up in a sourced file, so accept only these exact forms.
SHA256 = r"[0-9a-f]{64}"
FORMATS = {
    "BUILDROOT_VERSION": r"\d{4}\.\d{2}(\.\d+)?",
    "BUILDROOT_SHA256": SHA256,
    "LINUX_VERSION": r"\d+\.\d+(\.\d+)?",
    "LINUX_SHA256": SHA256,
    "DEBIAN_SNAPSHOT": r"\d{8}T\d{6}Z",
}
DEB_PATH = r"pool/main/[A-Za-z0-9.+~_/-]+\.deb"


def check(condition, message):
    if not condition:
        raise RuntimeError(message)
    return condition


def read_env(text):
    return dict(re.findall(r"(?m)^([A-Z][A-Z0-9_]*)=(\S+)$", text))


def replace_env(text, values):
    for key, value in values.items():
        check(re.fullmatch(FORMATS[key], value), f"{key} の値が不正です: {value!r}")
        text, count = re.subn(rf"(?m)^{key}=.*$", f"{key}={value}", text)
        check(count == 1, f"{key} が versions.env に 1 行だけ必要です")
    return text


def number(version):
    return tuple(map(int, version.split(".")))


def fetch(url):
    """Return the body and the URL it finally came from."""
    request = urllib.request.Request(url, headers={"User-Agent": "update-versions"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read(), response.geturl()


def latest_buildroot(page):
    found = re.findall(r"buildroot-(\d{4}\.\d{2}(?:\.\d+)?)\.tar\.xz\b", page)
    check(found, "Buildroot の最新版を読み取れません")
    return max(found, key=number)


def latest_linux(sums, current):
    # Stay on the configured series: another one needs a review of linux.config.
    series = ".".join(current.split(".")[:2])
    found = re.findall(rf"(?m)^({SHA256})  linux-({re.escape(series)}(?:\.\d+)?)\.tar\.xz$", sums)
    check(found, f"Linux {series} のハッシュが見つかりません")
    digest, version = max(found, key=lambda row: number(row[1]))
    return version, digest


def parse_packages(text):
    index = {}
    for stanza in text.split("\n\n"):
        fields = dict(re.findall(r"(?m)^(Package|Filename|SHA256|Depends): (.*)$", stanza))
        if fields:
            index.setdefault(fields["Package"], []).append(fields)
    return index


def update_debs(lock, index):
    """Resolve every locked package name again, following the kernel metapackage."""

    def only(name):
        check(len(index.get(name, [])) == 1, f"Debian の索引に {name} が 1 件だけ必要です")
        return index[name][0]

    lines = []
    for line in lock.splitlines():
        name = line.split()[1].rsplit("/", 1)[1].split("_")[0]
        if name.startswith("linux-image-"):
            name = re.findall(r"linux-image-[^ ,]+", only("linux-image-arm64")["Depends"])[0]
        package = only(name)
        check(
            re.fullmatch(DEB_PATH, package["Filename"]) and re.fullmatch(SHA256, package["SHA256"]),
            f"{name} の索引が不正です",
        )
        lines.append(f"{package['SHA256']}  {package['Filename']}\n")
    return "".join(lines)


def verify_release(signed, keyring):
    """Return the signed part of InRelease. Older keyrings may know only one of its signers."""
    check(
        keyring.is_file(),
        "署名の確認に debian-archive-keyring が必要です: sudo apt-get install debian-archive-keyring gpgv",
    )
    with tempfile.TemporaryDirectory() as tmp:
        source, output = Path(tmp) / "InRelease", Path(tmp) / "Release"
        source.write_bytes(signed)
        result = subprocess.run(
            ["gpgv", "--status-fd", "1", "--keyring", str(keyring), "--output", str(output), str(source)],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            check=False,
        )
        check(
            "[GNUPG:] VALIDSIG " in result.stdout and "[GNUPG:] BADSIG " not in result.stdout,
            "Debian の署名を確認できません",
        )
        return output.read_text()


def buildroot(env):
    version = latest_buildroot(fetch(f"{BUILDROOT}/download.html")[0].decode())
    signed = fetch(f"{BUILDROOT}/downloads/buildroot-{version}.tar.xz.sign")[0].decode()
    digest = check(
        re.search(rf"(?m)^SHA256: ({SHA256})  buildroot-{re.escape(version)}\.tar\.xz$", signed),
        f"Buildroot {version} のハッシュが見つかりません",
    )
    return f"{env['BUILDROOT_VERSION']} → {version}", dict(BUILDROOT_VERSION=version, BUILDROOT_SHA256=digest[1]), None


def linux(env):
    current = env["LINUX_VERSION"]
    sums = fetch(f"{KERNEL}/v{current.split('.')[0]}.x/sha256sums.asc")[0].decode()
    version, digest = latest_linux(sums, current)
    return f"{current} → {version}", dict(LINUX_VERSION=version, LINUX_SHA256=digest), None


def debian(env):
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    # The server redirects to the newest archive that exists. Keep that exact time.
    final = fetch(f"{SNAPSHOT}/{now}/")[1]
    time = check(
        re.fullmatch(rf"{re.escape(SNAPSHOT)}/({FORMATS['DEBIAN_SNAPSHOT']})/", final),
        "Debian snapshot の日時を特定できません",
    )
    check(time[1] != now, "Debian snapshot の日時を特定できません")
    base = f"{SNAPSHOT}/{time[1]}/{SUITE}"
    signed = fetch(f"{base}/InRelease")[0]
    release = verify_release(signed, KEYRING)
    path = "main/binary-arm64/Packages.xz"
    digest = check(
        re.search(rf"(?m)^ ({SHA256}) +\d+ {re.escape(path)}$", release), "Debian の索引のハッシュが見つかりません"
    )
    packed = fetch(f"{base}/{path}")[0]
    check(hashlib.sha256(packed).hexdigest() == digest[1], "Debian の索引のハッシュが一致しません")
    old = DEBS.read_text()
    new = update_debs(old, parse_packages(lzma.decompress(packed).decode()))
    changed = [
        (a.rsplit("/", 1)[1], b.rsplit("/", 1)[1])
        for a, b in zip(old.splitlines(), new.splitlines(), strict=True)
        if a != b
    ]
    if not changed:
        return f"{len(old.splitlines())} パッケージ", {}, None
    detail = "".join(f"\n    {a} → {b}" for a, b in changed)
    return f"{len(changed)} パッケージ{detail}", dict(DEBIAN_SNAPSHOT=time[1]), new


def main():
    sources = dict(buildroot=buildroot, linux=linux, debian=debian)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*", metavar="name", help="buildroot, linux or debian (default: all)")
    parser.add_argument("--write", action="store_true", help="rewrite versions.env and v2/packages.sha256")
    args = parser.parse_args()
    if unknown := set(args.names) - set(sources):
        parser.error(f"unknown name: {', '.join(sorted(unknown))}")
    failed = False
    for name in args.names or sources:
        text = ENV.read_text()
        env = read_env(text)
        try:
            summary, values, debs = sources[name](env)
            updated = replace_env(text, values)
        except (OSError, RuntimeError, http.client.HTTPException, lzma.LZMAError) as error:
            print(f"{name}  失敗: {error}", file=sys.stderr)
            failed = True
            continue
        if updated == text:
            print(f"{name}  最新: {summary.split(' → ')[0]}")
            continue
        print(f"{name}  {'更新しました' if args.write else '更新あり'}: {summary}")
        if args.write:
            if debs:
                DEBS.write_text(debs)
            ENV.write_text(updated)
    return failed


if __name__ == "__main__":
    sys.exit(main())
