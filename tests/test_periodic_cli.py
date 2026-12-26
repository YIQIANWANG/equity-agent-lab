"""Run the public CLI against synthetic jobs with both network and launchctl blocked."""

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from equity_agent_lab.__main__ import main

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
FIXTURES = ROOT / "tests/fixtures"
REVIEW = FIXTURES / "jobs/review.json"
HOLDOUT = FIXTURES / "jobs/holdout.json"
BUNDLE = (FIXTURES / "research.json").read_text(encoding="utf-8")


class PeriodicCliTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        home = patch.object(Path, "home", return_value=Path.cwd() / "home")
        home.start()
        self.addCleanup(home.stop)
        for target in ("equity_agent_lab.market.common.urlopen", "subprocess.run"):
            blocker = patch(target, side_effect=AssertionError("unexpected external call"))
            call = blocker.start()
            self.addCleanup(blocker.stop)
            self.addCleanup(call.assert_not_called)

    def cli(self, *args, stdin="", error=False):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["lab", *map(str, args)]), \
                patch.object(sys, "stdin", io.StringIO(stdin)), redirect_stdout(out), redirect_stderr(err):
            if error:
                with self.assertRaises(SystemExit) as status:
                    main()
                self.assertEqual(status.exception.code, 2)
                self.assertEqual(out.getvalue(), "")
            else:
                main()
        self.assertNotIn("PRIVATE_RESPONSE", out.getvalue() + err.getvalue())
        return None if error else json.loads(out.getvalue())

    def validate(self, data=BUNDLE):
        return self.cli("validate", "--plan", EXAMPLES / "screen.json", "--stdin", "--save",
                        "--strategy", ROOT / "examples/strategies/one-down.json",
                        "--strategy", ROOT / "examples/strategies/three-down.json",
                        "--train-end", "2025-01-17", "--end", "2025-01-24", stdin=data)

    def test_offline_jobs_reuse_manual_results_and_omit_raw_fields(self):
        holdout = self.cli("run", "--job", HOLDOUT)
        review = self.cli("run", "--job", REVIEW)
        self.assertEqual(list(Path.cwd().iterdir()), [])
        self.assertEqual(holdout["method"], "holdout-v1")
        self.assertEqual(review["method"], "joint-review-v1")
        self.assertTrue(review["synthetic"])
        for row in holdout["selection"]["ranking"]:
            self.assertEqual(set(row), {"rank", "symbol"})
        manual = self.validate()
        saved = Path("data/results") / f"holdout-v1-{manual['run_sha256']}.json"
        self.assertEqual(json.loads(saved.read_text(encoding="utf-8")), holdout)
        self.assertEqual(self.cli("analyze", "--selection", saved, "--brief", FIXTURES / "analysis.json",
                                  "--data", FIXTURES / "disclosures.json", "--save"), review)
        before = {p: p.stat().st_mtime_ns for p in saved.parent.iterdir()}
        self.assertEqual(len(before), 2)
        self.assertEqual(self.cli("run", "--job", HOLDOUT, "--save"), holdout)
        self.assertEqual(self.cli("run", "--job", REVIEW, "--save"), review)
        self.assertEqual({p: p.stat().st_mtime_ns for p in saved.parent.iterdir()}, before)

    def test_history_filter_detail_and_direction_of_comparison(self):
        original = self.cli("run", "--job", HOLDOUT, "--save")
        review = self.cli("run", "--job", REVIEW, "--save")
        changed = json.loads(BUNDLE)
        changed["benchmark"]["data"][-1]["close"] = 110
        before = original["run_sha256"]
        after = self.validate(json.dumps(changed))["run_sha256"]
        self.assertNotEqual(before, after)
        listing = self.cli("history", "--method", "holdout-v1", "--limit", "1")
        self.assertEqual((listing["total"], len(listing["records"]), listing["invalid"]), (2, 1, []))
        self.assertIn(listing["records"][0]["id"], (before, after))
        self.assertEqual(self.cli("history", before[:12]), original)
        self.assertEqual(self.cli("history", review["run_sha256"]), review)
        comparison = self.cli("compare", before[:12], after)
        self.assertEqual((comparison["before_id"], comparison["after_id"]), (before, after))
        self.assertEqual(comparison["direction"], "after_minus_before")
        self.assertFalse(comparison["training_changed"])
        self.assertLess(comparison["out_of_sample"]["excess_return_pp"]["delta"], 0)
        self.cli("compare", before, review["run_sha256"], error=True)
        self.cli("history", before, "--limit", "2", error=True)
        self.cli("history", "--limit", "0", error=True)

    def test_schedule_preview_only_describes_the_manual_command(self):
        for job, flags in ((REVIEW, ["--save"]), (EXAMPLES / "jobs/daily-screen.json", [])):
            preview = self.cli("schedule", "preview", "--job", job, "--at", "16:05",
                               "--weekday", "5", *flags)
            plist = preview["plist"]
            self.assertEqual(plist["WorkingDirectory"], str(Path.cwd()))
            self.assertEqual(plist["StartCalendarInterval"], {"Hour": 16, "Minute": 5, "Weekday": 5})
            self.assertEqual(plist["ProgramArguments"], [
                os.path.abspath(sys.executable), "-B", "-m", "equity_agent_lab",
                "run", "--job", str(job), *flags,
            ])
        self.assertEqual(list(Path.cwd().iterdir()), [])

    def test_invalid_job_is_offline_and_only_explicit_save_logs_failure(self):
        path = Path("bad.json")
        path.write_text('{"source": "online", "source": "PRIVATE_RESPONSE"}', encoding="utf-8")
        self.cli("run", "--job", path, error=True)
        self.cli("schedule", "preview", "--job", path, "--at", "16:00", error=True)
        self.assertFalse(Path("data/results").exists())
        self.cli("run", "--job", path, "--save", error=True)
        listing = self.cli("history", "--method", "failure-v1")
        self.assertEqual(listing["total"], 1)
        failed = self.cli("history", listing["records"][0]["id"])
        self.assertEqual((failed["method"], failed["stage"]), ("failure-v1", "job"))

    def test_partial_run_keeps_usable_report_and_signals_incomplete_input(self):
        bundle = json.loads(BUNDLE)
        bundle["histories"].pop("600519.SH")
        Path("partial.json").write_text(json.dumps(bundle))
        path = Path("task.json")
        path.write_text(json.dumps({"command": "screen", "source": "offline", "schema_version": 1,
                                    "plan": str(EXAMPLES / "screen.json"), "data": "partial.json"}))
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["lab", "run", "--job", str(path), "--save"]), \
                redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as status:
            main()
        self.assertEqual(status.exception.code, 1)
        self.assertEqual(json.loads(out.getvalue())["unavailable"][0]["symbol"], "600519.SH")
        self.assertIn("unavailable", err.getvalue())
        self.assertEqual(self.cli("history")["records"][0]["unavailable"], 1)

    def test_joint_review_missing_financials_signals_incomplete_input(self):
        config = json.loads(REVIEW.read_text())
        for key in ("plan", "data", "brief"):
            config[key] = str(REVIEW.parent / config[key])
        bundle = json.loads((FIXTURES / "disclosures.json").read_text())
        bundle["financials"].pop("600036.SH")
        Path("partial.json").write_text(json.dumps(bundle))
        Path("task.json").write_text(json.dumps({**config, "disclosures": "partial.json"}))
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["lab", "run", "--job", "task.json"]), \
                redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as status:
            main()
        self.assertEqual(status.exception.code, 1)
        self.assertIn("gaps", err.getvalue())
        self.assertEqual(json.loads(out.getvalue())["companies"][0]["status"], "partial")
        self.assertFalse(Path("data/results").exists())
