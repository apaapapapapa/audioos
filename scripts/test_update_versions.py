"""Offline checks for versions.env, its users and the updater."""

import importlib.util
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("update_versions", ROOT / "scripts/update-versions.py")
assert spec and spec.loader
update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update)
A, B = "a" * 64, "b" * 64


class Versions(unittest.TestCase):
    def test_bash_and_python_read_the_same_values(self):
        env = update.read_env(update.ENV.read_text())
        self.assertEqual(set(env), {"FNM_VERSION", *update.FORMATS})
        for key, pattern in update.FORMATS.items():
            self.assertRegex(env[key], rf"\A{pattern}\Z")
        script = 'source "$1"; shift; for k; do echo "$k=${!k}"; done'
        shown = subprocess.run(
            ["bash", "-euc", script, "_", update.ENV, *env], capture_output=True, text=True, check=True
        ).stdout
        self.assertEqual(update.read_env(shown), env)

    def test_versions_are_defined_only_once(self):
        # Recorded results in docs/evidence and the frozen V5-V7 kit keep their original versions.
        pinned = re.compile(
            r"playwright==\d|buildroot-\d|linux-\d+\.\d|archive/debian/\d"
            r"|CUSTOM_VERSION_VALUE=\"\d|--version '?=?\d[\d.]*'? fnm"
        )
        files = [
            *ROOT.glob(".github/workflows/*.yml"),
            *ROOT.glob("docs/*.md"),
            ROOT / "README.md",
            *(
                p
                for p in ROOT.glob("scripts/**/*")
                if p.is_file()
                and "v5-v7" not in p.parts
                and p.suffix in {".sh", ".py", ""}
                and p != Path(__file__).resolve()
            ),
            ROOT / "scripts/v3/audioos_defconfig",
        ]
        found = [
            f"{p.relative_to(ROOT)}:{n}"
            for p in files
            for n, line in enumerate(p.read_text().splitlines(), 1)
            if pinned.search(line)
        ]
        self.assertEqual(found, [], "use scripts/versions.env, or pyproject.toml for Playwright")

    def test_newest_releases(self):
        page = "".join(
            f'<a href="/downloads/buildroot-{v}.tar.xz">' for v in ("2026.08.10", "2026.11", "2026.08.9", "2026.11-rc3")
        )
        self.assertEqual(update.latest_buildroot(page), "2026.11")
        sums = f"{A}  linux-6.18.9.tar.xz\n{B}  linux-6.18.71.tar.xz\n{A}  linux-6.19.1.tar.xz\n{A}  linux-6.18.99.tar.gz\n"
        self.assertEqual(update.latest_linux(sums, "6.18.7"), ("6.18.71", B))
        with self.assertRaises(RuntimeError):
            update.latest_linux(sums, "6.1.5")

    def test_env_accepts_only_exact_values(self):
        text = "# note\nLINUX_VERSION=6.18.7\n"
        self.assertEqual(update.replace_env(text, {"LINUX_VERSION": "6.18.71"}), "# note\nLINUX_VERSION=6.18.71\n")
        for bad in ("6.18.71; id", "6.18.71\n", "$(id)", ""):
            with self.assertRaises(RuntimeError):
                update.replace_env(text, {"LINUX_VERSION": bad})
        with self.assertRaises(RuntimeError):
            update.replace_env(text, {"LINUX_SHA256": A})

    def test_debian_lock_follows_the_kernel(self):
        def stanza(name, path, depends="libc6"):
            return f"Package: {name}\nDepends: {depends}\nFilename: {path}\nSHA256: {B}\n"

        kernel, library = (
            "pool/main/l/k/linux-image-6.12.9+deb13-arm64_6.12.9-1_arm64.deb",
            "pool/main/z/z/zlib1g_2_arm64.deb",
        )
        index = update.parse_packages(
            "\n".join(
                [
                    stanza(
                        "linux-image-arm64", "pool/main/l/k/meta.deb", "linux-image-6.12.9+deb13-arm64 (= 6.12.9-1)"
                    ),
                    stanza("linux-image-6.12.9+deb13-arm64", kernel),
                    stanza("zlib1g", library),
                ]
            )
        )
        lock = f"{A}  pool/main/l/k/linux-image-6.12.8+deb13-arm64_6.12.8-1_arm64.deb\n{A}  pool/main/z/z/zlib1g_1_arm64.deb\n"
        self.assertEqual(update.update_debs(lock, index), f"{B}  {kernel}\n{B}  {library}\n")
        del index["zlib1g"]
        with self.assertRaises(RuntimeError):
            update.update_debs(lock, index)


if __name__ == "__main__":
    unittest.main()
