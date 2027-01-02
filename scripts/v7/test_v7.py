"""V7 plan, measurement and evidence regression tests. The corruption case needs the kit."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import run_v7 as v7
from metrics import interval, network, summarize


class Regression(unittest.TestCase):
    def test_order_and_duration(self):
        for case, duration in [("smoke", 4), ("pilot", 12), ("compare", 1800), ("endurance", 28800)]:
            ids, seconds, order = v7.program(case)
            self.assertEqual(len(ids) * seconds, duration)
            self.assertEqual(ids, [1, 2, 3, 4] * (len(ids) // 4))
            if case in ("pilot", "compare"):
                for col in zip(*order):
                    self.assertCountEqual(col, v7.MODES)
                self.assertEqual(len(order), 3)
            elif case == "endurance":
                self.assertEqual(order, [("album", "track", "streaming")])
            else:
                self.assertEqual(order, [v7.MODES])
        self.assertEqual(v7.program("endurance", "track")[2], [("track",)])
        with self.assertRaises(RuntimeError):
            v7.program("compare", "album")

    def test_weighted_counters(self):
        a = (dict(worker_rchar=15, system_irq=30), 100, 120)
        b = (dict(worker_rchar=95, system_irq=36), 110, 120)
        d = interval(a, b, (5, 4), (105, 14))
        row = dict(counts=d, observer_ns=6, rss_kib=110)
        total = summarize([row, dict(row, counts=dict(d, elapsed_ns=300))])
        self.assertEqual((total["cpu_percent"], total["worker_rchar"], total["system_irq"]), (5, 160, 12))
        with self.assertRaises(RuntimeError):
            interval(b, a, (5, 4), (105, 14))
        with self.assertRaises(RuntimeError):
            summarize([])

    def test_network(self):
        self.assertEqual(
            network(["", "", "  lo: 1 0 0 0 0 0 0 0 2", "eth0: 3 0 0 0 0 0 0 0 5"]), {"lo": (1, 2), "eth0": (3, 5)}
        )
        with self.assertRaises(RuntimeError):
            network(["", ""])

    def test_failed_or_shortened_trials_cannot_pass(self):
        with self.assertRaisesRegex(RuntimeError, "failed"):
            v7.validate("endurance", [("album",)], [dict(mode="album", result="FAIL")])
        with self.assertRaisesRegex(RuntimeError, "missing trial"):
            v7.validate("endurance", [v7.MODES], [])
        with self.assertRaisesRegex(RuntimeError, "invalid order"):
            v7.validate("compare", [v7.MODES], [dict(mode=m) for m in v7.MODES])

    def test_corrupt_pcm_in_memory_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            inputs = Path(tmp) / "input"
            files = v7.v5.prepare(inputs, [1], 1)
            with files[0].open("r+b") as f:
                f.seek(44)
                f.write(b"\xff")
            path = Path(tmp) / "invalid"
            with self.assertRaisesRegex(RuntimeError, "Host error"):
                v7.trial(inputs, path, files, "album", [1], 1)
            self.assertIn("PCM mismatch", (path / "host.log").read_text())
            self.assertFalse((path / "events.txt").read_bytes())


def verify_archive(path, case):
    ids, seconds, order = v7.program(case)
    with ZipFile(path) as z:
        v7.check(z.testzip() is None, "invalid evidence ZIP")
        summary = json.loads(z.read("summary.json"))
        v7.check(summary["case"] == case and summary["result"] == "PASS", "wrong case or failed")
        v7.validate(case, order, summary["trials"])
        expected = {"summary.json", "report.md"}
        for i, report in enumerate(summary["trials"]):
            mode = report["mode"]
            prefix = f"{1 + i // 3}-{mode}/"
            expected.update(
                prefix + s
                for s in ("result.json", "progress.json", "phases.jsonl", "times.bin", "events.txt", "host.log")
            )
            v7.check(json.loads(z.read(prefix + "result.json")) == report, "summary mismatch")
            v7.check(len(z.read(prefix + "times.bin")) == 8 * report["samples"], "lost samples")
            v7.check(len(z.read(prefix + "events.txt").splitlines()) == len(ids), "lost drains")
            rows = [json.loads(r) for r in z.read(prefix + "phases.jsonl").splitlines()]
            v7.check(len(rows) == 2 * len(ids), "lost phase data")
            for n, key in enumerate(ids):
                pre, play = rows[n * 2 : n * 2 + 2]
                v7.check(
                    (pre["phase"], play["phase"]) == ("prepare", "play")
                    and pre["seq"] == play["seq"] == n + 1
                    and pre["key"] == play["key"] == key,
                    "wrong phase or order",
                )
                rate, bits = v7.v5.fmt(key)
                pcm = seconds * rate * (bits // 4)
                v7.check(
                    play["counts"]["worker_rchar"] == (pcm if mode == "streaming" else 0),
                    "unexpected playback read volume",
                )
                v7.check(
                    play["counts"]["worker_syscr"] == (seconds * 50 if mode == "streaming" else 0),
                    "unexpected number of reads",
                )
                if mode == "track" or (mode == "album" and not n):
                    v7.check(pre["counts"]["worker_rchar"] >= pcm, "preload not captured")
            for phase, samples in [("prepare", rows[::2]), ("play", rows[1::2])]:
                v7.check(summarize(samples) == report[phase], "phase summary mismatch")
        v7.check(set(z.namelist()) == expected, "unintended or missing ZIP entries")
        if case == "smoke":
            with unittest.TestCase().assertRaisesRegex(RuntimeError, "incomplete trial"):
                v7.validate("endurance", v7.program("endurance")[2], list(reversed(summary["trials"])))
    print("V7 archive verified", case, len(summary["trials"]), "trials")


if __name__ == "__main__":
    if len(sys.argv) == 3:
        verify_archive(*sys.argv[1:])
    else:
        unittest.main()
