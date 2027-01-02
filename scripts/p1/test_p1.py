"""P1 plan, evidence, and rejection checks. No PMU or DAC required."""

from collections import Counter
import json
from pathlib import Path
import sys
import tempfile
from typing import Any
import unittest
from zipfile import ZipFile

from bench import differences, trials
from plans import playlist
from runner import classify
from counters import finalize, normalize


class Plans(unittest.TestCase):
    def test_reuse(self):
        for smoke in (False, True):
            a, b = (playlist(arm, smoke) for arm in ("long", "short"))
            self.assertEqual(a[0], b[0])
            self.assertNotEqual(a[1], b[1])
            self.assertEqual(Counter(a[1]), Counter(b[1]))
            self.assertEqual([a[0][i - 1] for i in a[1]], [b[0][i - 1] for i in b[1]])
            self.assertEqual(a[2:], b[2:])
            self.assertEqual(len(a[1]) * a[2], 12 if smoke else 1800)
            if not smoke:
                self.assertEqual(24 * 44100 * a[2] * 4, 63504000)
                self.assertEqual(len(a[3]), 72)
                self.assertEqual(a[3][:7], [27, 28, 29, 30, 31, 32, 35])

    def test_pairs(self):
        self.assertEqual(trials("reuse", False, False), ["long", "short", "short", "long", "long", "short"])
        self.assertEqual(trials("baseline", False, False), ["album"] * 10)
        rows = []
        for arm in trials("pure", False, True):
            n = 12 if arm == "pure" else 15
            rows.append(
                dict(
                    arm=arm,
                    host_sha256="h",
                    plugin_sha256="p",
                    wav_sha256=["w"],
                    allowed=[1],
                    worker=[1],
                    max_pcm_bytes=16,
                    keys=[1],
                    seconds=15,
                    frames=4,
                    windows=[],
                    service_p999_ns=n,
                    service_max_ns=n,
                    min_buffer_ns=n,
                    peak_rss_kib=n,
                    play=dict(cpu_ns=n),
                    prepare=dict(cpu_ns=n),
                )
            )
        result = differences("pure", rows)
        self.assertEqual([d["play_cpu_ns"] for d in result["pairs"]], [-3] * 3)
        rows[0]["host_sha256"] = "different"
        with self.assertRaisesRegex(RuntimeError, "mismatched"):
            differences("pure", rows)

    def test_attribution(self):
        c = dict(syscw=3, wchar=48421, worker_syscw=2, worker_wchar=48064)
        match = classify(c, 47992, 72, 357)
        self.assertEqual(match["extra_worker_bytes"], 0)
        self.assertEqual(match["extra_host_writes"], 0)
        self.assertEqual(classify(c, 47991, 72, 357)["extra_host_bytes"], 1)

    def test_counter_windows(self):
        event = [1, 1, 44100, 16, 661500, 0, 15 * 10**9, 1, 0, 0, 749, 80]
        sample: dict[str, Any] = dict(
            seq=1, primary="raw", before={"raw": [2 * 10**9, 100, 0, 0]}, after={"raw": [12 * 10**9, 541, 100, 100]}
        )
        self.assertEqual(normalize(sample, event)["raw"]["frames"], 441000)
        raw = (" ".join(map(str, event)) + "\n").encode()
        with tempfile.TemporaryDirectory() as tmp:
            result = finalize([sample], raw, [1], Path(tmp))
            self.assertEqual(result["median_per_million"], 1000)
            with self.assertRaisesRegex(RuntimeError, "missing"):
                finalize([sample], raw, [1, 2], Path(tmp))
            sample["after"]["raw"][-1] = 75
            with self.assertRaisesRegex(RuntimeError, "running fraction"):
                finalize([sample], raw, [1], Path(tmp))
        event[8] = 1
        with self.assertRaisesRegex(RuntimeError, "stalled"):
            normalize(sample, event)


def verify(path):
    with ZipFile(path) as z:
        assert z.testzip() is None
        run = json.loads(z.read("summary.json"))
        assert run["status"] == "PASS"
        assert [r["arm"] for r in run["trials"]] == run["plan"]
        assert not any(s.endswith(".wav") for s in z.namelist())
        for n, r in enumerate(run["trials"], 1):
            prefix = f"{n:02}-{r['arm']}/"
            assert r == json.loads(z.read(prefix + "result.json"))
            assert r["terminal"]["memoryBytes"] == 0 and r["shortages"] == 0
            assert len(z.read(prefix + "events.txt").splitlines()) == r["tracks"]
            assert len(z.read(prefix + "times.bin")) == 8 * r["samples"]
            assert len(z.read(prefix + "phases.jsonl").splitlines()) == 2 * r["tracks"]
            if run["case"] == "affinity":
                expected = None if r["arm"] == "album" else run["requested_cpu"]
                assert r["pin"] == expected
                assert r["worker"] == (r["allowed"] if expected is None else [expected])
                assert r["placement"]["elapsed_ns"] >= r["expected_s"] * 10**9
                print("P1 worker", r["worker"], r["placement"].get("migrations", "unavailable"))
            if r["arm"] == "pure":
                assert json.loads(z.read(prefix + "pure.json"))["frames"] == r["frames"]
            if run["pmu_requested"] or run.get("task_clock"):
                assert len(json.loads(z.read(prefix + "windows.json"))) == len(r["windows"])
            print(
                f"P1 {r['arm']} frames={r['frames']} min_ns={r['min_buffer_ns']} "
                f"worker writes={r['play']['worker_syscw']} host writes={r['play']['syscw']} "
                f"storage={r['play']['write_bytes']} residual={r['attribution']['extra_host_bytes']}"
            )
        if "comparison" in run:
            assert run["comparison"] == differences(run["case"], run["trials"])
        if run["case"] == "io":
            assert run["io_explained"]
            assert run["trials"][-1]["play"]["write_bytes"] == 0


if __name__ == "__main__":
    if not __debug__:
        sys.exit("verification requires Python assertions")
    if len(sys.argv) == 1:
        unittest.main()
    else:
        for name in sys.argv[1:]:
            verify(name)
