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
                (root / "SHA256SUMS").write_text("".join(
                    f"{hashlib.sha256((root / f).read_bytes()).hexdigest()}  {f}\n" for f in files
                ))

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
