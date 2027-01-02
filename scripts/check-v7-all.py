"""Exercise the field launcher's full-size plan and session handling without a 24 h wait."""

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent / "v5-v7"))
import start

ORDER = ["v7-album", "v7-track", "v7-streaming"]


class Endurance(unittest.TestCase):
    def test_independent_eight_hour_trials(self):
        self.assertEqual(start.PLANS["v7-all"], ORDER)
        for name in ORDER:
            mode = name[3:]
            self.assertEqual(start.PLANS[name], [name])
            self.assertEqual(start.CASES[name][0], 28800)
            self.assertEqual(list(start.specs(name)), [("1-" + mode, mode, 80, [1, 2, 3, 4] * 60, 120)])
            args = start.invocation(name, Path("kit"), Path("data"))
            self.assertEqual(args[-5:], ["endurance", "--out", "data", "--mode", mode])

    def test_bad_event_is_archived_but_not_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "results"
            case = root / "01-v7-album"
            folder = case / "data" / "1-album"
            folder.mkdir(parents=True)
            corrupted = b"1 1 44100 16 5292000 1 2 3 0 0 5999 \xff\n"
            (folder / "events.txt").write_bytes(corrupted)
            self.assertEqual(start.progress(case, "v7-album"), "0/240 曲完了")
            with zipfile.ZipFile(start.archive(root)) as z:
                self.assertEqual(z.read("01-v7-album/data/1-album/events.txt"), corrupted)

    def test_session(self):
        ok = ("PASS", "")
        cases: list[tuple[list[Any], str, int]] = [
            ([ok, ok, ok], "PASS", 0),
            ([ok, ("FAIL", "test failure"), ok], "FAIL", 1),
            ([RuntimeError("invalid evidence"), ok, ok], "FAIL", 1),
            ([ok, KeyboardInterrupt()], "INCOMPLETE", 2),
            ([("INCOMPLETE", "suspended")], "INCOMPLETE", 2),
        ]
        for outcomes, status, code in cases:
            with self.subTest(outcomes=outcomes), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                for path in ("v5/build.json", "v7/build-v7.json"):
                    (root / path).parent.mkdir()
                    (root / path).write_text("{}")
                args = SimpleNamespace(command="v7-all", no_timer=False)
                env = dict(kernel="test", architecture="test", virtualization="test")
                with (
                    patch.object(start, "RESULTS", root),
                    patch.object(start, "trial", side_effect=outcomes) as trial,
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    self.assertEqual(start.run(args, root, env), code)
                called = [call.args[0] for call in trial.call_args_list]
                self.assertEqual(called, ORDER[: len(outcomes)])
                with zipfile.ZipFile(next(root.glob("*.zip"))) as z:
                    self.assertIsNone(z.testzip())
                    session = json.loads(z.read("session.json"))
                    self.assertEqual(session["status"], status)
                    self.assertEqual([s["case"] for s in session["stages"]], called)
                    self.assertEqual(session["plan"], ORDER)
                    self.assertEqual(
                        [s["status"] for s in session["stages"]],
                        [r[0] if isinstance(r, tuple) else status for r in outcomes],
                    )
                    self.assertNotIn("RUNNING", z.read("report.md").decode())
                    self.assertEqual(len({s["folder"] for s in session["stages"]}), len(called))


if __name__ == "__main__":
    unittest.main()
