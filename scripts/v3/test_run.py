"""Fail closed when the wrong VM starts, checks are missing, or saved images change."""

import hashlib
import tempfile
import unittest
from pathlib import Path

import run


class Verification(unittest.TestCase):
    def test_original_and_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in run.FILES:
                (root / name).write_text(name)

            def manifest(files):
                (root / "SHA256SUMS").write_text(
                    "".join(f"{hashlib.sha256((root / f).read_bytes()).hexdigest()}  {f}\n" for f in files)
                )

            manifest(run.FILES)
            saved = run.verify(root)
            manifest(run.FILES[:1])
            with self.assertRaises(ValueError):
                run.verify(root)
            manifest(run.FILES)
            (root / "target.ext4").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                run.verify(root)
            manifest(run.FILES)
            with self.assertRaises(ValueError):
                run.verify(root, saved)

    def test_exact_evidence(self):
        serial = """V3_BOOT baseline host systemd USB-Audio
V3_PCM 44100 S16_LE 2 32771 identical
V3_PCM 48000 S16_LE 2 32771 identical
V3_PCM 96000 S24_3LE 2 32771 identical
V3_PCM 192000 S24_3LE 2 32771 identical
V3_PCM 192000 S32_LE 2 32771 identical
V3_PASS baseline host
V3_SERVICE host active restarts=0
"""
        run.check_serial(serial, "baseline", "host")
        for marker in ("V3_PCM 48000", "V3_SERVICE"):
            prompted = serial.replace(marker, "audioos-v3 login: " + marker)
            run.check_serial(prompted, "baseline", "host")
            for invalid in (
                prompted.replace("restarts=0", "restarts=1"),
                prompted.replace("audioos-v3 login: ", "unknown prefix "),
            ):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    run.check_serial(invalid, "baseline", "host")
        # The line seen in CI: console queries and a prompt reset in front of the marker.
        noise = (
            "\x1bP+q6E616D65\x1b\\\x1b[18t\x1b7\x1b[32766;32766H\x1b[6n\x1b8\x1b[!p\x1b]104\x1b\\"
            "\x1b[0m\x1b[?7h\x1b[1G\x1b[0J\x1b]3008;start=1b03;user=root\x07\x1b7\x1b[6n\x1b8"
        )
        for marker in ("V3_BOOT", "V3_PCM 96000", "V3_PASS", "V3_SERVICE"):
            noisy = serial.replace(marker, noise + marker)
            run.check_serial(noisy, "baseline", "host")
            run.check_serial(noisy.replace(marker, "audioos-v3 login: " + marker), "baseline", "host")
            with self.subTest(marker=marker), self.assertRaises(ValueError):
                run.check_serial(noisy.replace("restarts=0", "restarts=1"), "baseline", "host")
        with self.assertRaises(ValueError):
            run.check_serial(serial.replace("V3_SERVICE", "\x1b[0mtext V3_SERVICE"), "baseline", "host")
        self.assertEqual(run.ESCAPES.sub("", "a\x1b[1;2Hb\x1b]0;t\x07c\x1b7d"), "abcd")
        for changed in (
            serial + "audioos-v3 login: V3_PASS baseline host\n",
            serial.replace("baseline", "candidate"),
            serial.replace("host", "target"),
            serial.replace("S24_3LE", "S24_LE"),
            serial.replace("32771", "32770"),
            serial.replace("restarts=0", "restarts=1"),
            serial + serial,
            serial + "Kernel panic",
            "V3_PASS baseline host\n",
        ):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                run.check_serial(changed, "baseline", "host")


if __name__ == "__main__":
    unittest.main()
