import contextlib
import io
import signal
import tempfile
import unittest
from itertools import pairwise
from pathlib import Path
from unittest.mock import patch

import run


class Acceptance(unittest.TestCase):
    def test_fixed_plans(self):
        ids, seconds = run.program("switch")
        rates = [run.fmt(key)[0] for key in ids]
        self.assertEqual((len(ids), seconds), (151, 1))
        self.assertEqual(sum(a == b for a, b in pairwise(rates)), 100)
        self.assertEqual(sum(a != b for a, b in pairwise(rates)), 50)
        for case, expected in [("endurance", 28800), ("compare", 1800), ("compare-buffer", 1800)]:
            ids, seconds = run.program(case)
            self.assertLessEqual(len(ids), 256)
            self.assertEqual(len(ids) * seconds, expected)
            self.assertEqual([ids.count(i) * seconds for i in range(1, 5)], [expected // 4] * 4)
            self.assertEqual(sum(run.fmt(i)[0] for i in ids) * seconds, 380100 * expected // 4)

    def test_reject_incomplete_or_fast_output(self):
        line = "1 1 44100 16 44100 100 1000000100 59999990 0 0 49 80"
        args = [line, list(range(49)), [1], 1, 0, run.NS + 500, run.NS + 500]
        self.assertEqual(run.evaluate(*args)["frames"], 44100)
        for i, value in [
            (0, ""),
            (0, line + "\n" + line),
            (0, line.replace("44100 1", "44099 1")),
            (0, line.replace("1000000100", "1000000099")),
            (1, [0] * 48),
            (2, [2]),
            (5, run.NS - 1),
            (6, run.NS - 1),
        ]:
            with self.subTest(i=i, value=value), self.assertRaises(RuntimeError):
                run.evaluate(*args[:i], value, *args[i + 1 :])

    def test_buffer_capacity_is_measured_not_assumed(self):
        args = [list(range(49)), [1], 1, 0, run.NS, run.NS]
        line = "1 1 44100 16 44100 0 1000000000 479000000 0 0 49 500"
        with self.assertRaisesRegex(RuntimeError, "buffer size"):
            run.evaluate(line, *args)
        run.evaluate(line, *args, buffer_ms=500)
        with self.assertRaisesRegex(RuntimeError, "buffer measurement"):
            run.evaluate(line.replace("479000000", "480000001"), *args, buffer_ms=500)
        with self.assertRaisesRegex(RuntimeError, "buffer size"):
            run.evaluate(line.replace("49 500", "49 80"), *args, buffer_ms=500)

    def test_nearest_rank(self):
        line = "1 3 96000 24 2880000 0 30000000000 59000000 0 0 1499 80"
        result = run.evaluate(line, range(1, 1500), [3], 30, 0, 30 * run.NS, 30 * run.NS)
        self.assertEqual((result["service_p999_ns"], result["service_max_ns"]), (1498, 1499))

    def test_corrupt_frame_fails_through_packaged_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "bad"
            files = run.prepare(root, [3], 1)
            with files[-1].open("r+b") as stream:
                stream.seek(44 + 6 * 95999 + 5)
                stream.write(b"\0")
            out = root / "trial"
            with self.assertRaisesRegex(RuntimeError, "Host error"):
                run.trial(root, out, files, [3], 1)
            self.assertIn("PCM mismatch at track 1 frame 95999", (out / "host.log").read_text())
            self.assertIn("FAIL", (out / "result.json").read_text())
            self.assertFalse((out / "events.txt").read_text())

    def test_scheduling_stalls(self):
        # Same 250 ms pause on each setting, then exceed the longer queue as well.
        for size, pause, expected in [(80, 0.25, "FAIL"), (500, 0.25, "PASS"), (500, 0.67, "FAIL")]:
            with self.subTest(buffer_ms=size, pause=pause):
                self.stall_trial(size, pause, expected)

    def stall_trial(self, size, pause, expected):
        original = run.observe

        def observe(host, *args):
            original_request = run.request

            def pause_once(queue=None):
                state = original_request(queue)
                if queue is not None:
                    run.time.sleep(0.3)
                    host.send_signal(signal.SIGSTOP)
                    try:
                        run.time.sleep(pause)
                    finally:
                        host.send_signal(signal.SIGCONT)
                return state

            with patch.object(run, "request", pause_once):
                return original(host, *args)

        with tempfile.TemporaryDirectory() as tmp, patch.object(run, "observe", observe):
            root = Path(tmp) / "stall"
            files = run.prepare(root, [1], 2)
            with contextlib.redirect_stdout(io.StringIO()):
                result = run.trial(root, root / "trial", files, [1], 2, buffer_ms=size)
            self.assertEqual(result["buffer_ms"], size)
            self.assertEqual(result["frames"], 88200)
            self.assertEqual(result["result"], expected)
            if expected == "FAIL":
                self.assertEqual(result["min_buffer_ns"], 0)
                self.assertGreaterEqual(result["shortages"], 1)
                self.assertGreater(result["monotonic_s"], 2.1)
            else:
                self.assertEqual(result["shortages"], 0)
                self.assertGreater(result["min_buffer_ns"], 0)
                self.assertLess(result["min_buffer_ns"], 300_000_000)


if __name__ == "__main__":
    unittest.main()
