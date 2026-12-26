"""Exercise scheduled and manual execution against the same in-memory research inputs."""

import json
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from equity_agent_lab import market
from equity_agent_lab.backtest import run_backtest
from equity_agent_lab.market.common import SHANGHAI
from equity_agent_lab.periodic import (
    compare_records,
    list_records,
    read_record,
    run_job,
    schedule,
)
from equity_agent_lab.periodic.runner import JobError, latest_close
from equity_agent_lab.research import screen
from equity_agent_lab.storage import backtest_record, save_research

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
FIXTURES = ROOT / "tests/fixtures"
JOBS = FIXTURES / "jobs"
STRATEGY = ROOT / "examples/strategies/three-down.json"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class PeriodicTest(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.directory = self.root / "results"
        self.file = self.root / "case.json"
        offline = patch("equity_agent_lab.market.common.urlopen", side_effect=AssertionError("offline"))
        offline.start()
        self.addCleanup(offline.stop)

    def write(self, command, source="offline", **options):
        self.file.write_text(json.dumps({"command": command, "source": source, "schema_version": 1,
                                         **options}, default=str), encoding="utf-8")
        return self.file

    def test_all_manual_formats_can_be_listed_read_and_compared(self):
        for command, fields, expected in (
            ("summarize", {"data": FIXTURES / "synthetic.json"}, "close-summary-v1"),
            ("backtest", {"data": FIXTURES / "backtest.json", "strategy": STRATEGY}, "daily-long-v1"),
            ("screen", {"plan": EXAMPLES / "screen.json", "data": FIXTURES / "research.json"}, "screen-v1"),
            ("validate", None, "holdout-v1"), ("analyze", None, "joint-review-v1"),
        ):
            with self.subTest(command=command):
                if fields:
                    path = self.write(command, **fields)
                else:
                    path = JOBS / ("holdout.json" if command == "validate" else "review.json")
                result = run_job(path, directory=self.directory)
                self.assertEqual(result["method"], expected)
                row, = list_records(self.directory, method=expected)["records"]
                self.assertEqual(read_record(row["id"][:10], self.directory), result)
                diff = compare_records(row["id"][:8], row["id"], self.directory)
                self.assertEqual(diff["before_id"], diff["after_id"])
                self.assertEqual(diff["method"], expected)
        self.assertEqual(list_records(self.directory)["total"], 5)
        self.assertEqual(len(list_records(self.directory, limit=2)["records"]), 2)

    def test_offline_backtest_and_screen_reuse_the_manual_file(self):
        backtest = self.write("backtest", data=FIXTURES / "backtest.json", strategy=STRATEGY)
        expected = run_backtest(read(STRATEGY), read(FIXTURES / "backtest.json"))
        self.assertEqual(run_job(backtest), backtest_record(expected))
        self.assertFalse(self.directory.exists())
        stock_plan, data = EXAMPLES / "screen.json", FIXTURES / "research.json"
        path = save_research(screen(read(stock_plan), read(data)), self.directory)
        original = (path.read_bytes(), path.stat().st_mtime_ns)
        run_job(self.write("screen", plan=stock_plan, data=data), directory=self.directory)
        self.assertEqual(original, (path.read_bytes(), path.stat().st_mtime_ns))
        self.assertEqual(list(self.directory.iterdir()), [path])

    def test_offline_joint_review_can_reuse_a_frozen_holdout(self):
        run_job(JOBS / "holdout.json", directory=self.directory)
        result, = self.directory.iterdir()
        path = self.write("analyze", selection=result, brief=FIXTURES / "analysis.json",
                          disclosures=FIXTURES / "disclosures.json")
        self.assertEqual(run_job(path), run_job(JOBS / "review.json"))

    def test_failures_are_diagnosable_deduplicated_and_do_not_block_recovery(self):
        raw = self.root / "bad.json"
        raw.write_text('{"broken": "PRIVATE_RESPONSE",', encoding="utf-8")
        self.write("backtest", data=raw, strategy=STRATEGY)
        with self.assertRaisesRegex(JobError, "data"):
            run_job(self.file)
        self.assertFalse(self.directory.exists())
        for _ in range(2):
            with self.assertRaisesRegex(JobError, "data.*JSON"):
                run_job(self.file, directory=self.directory)
        file, = self.directory.iterdir()
        self.assertNotIn("PRIVATE_RESPONSE", file.read_text())
        self.assertNotIn(str(self.root), file.read_text())
        row, = list_records(self.directory, method="failure-v1")["records"]
        self.assertEqual((row["job"], row["stage"]), ("case.json", "data"))
        with self.assertRaisesRegex(ValueError, "失败摘要"):
            compare_records(row["id"], row["id"], self.directory)
        raw.write_text((FIXTURES / "backtest.json").read_text())
        run_job(self.file, directory=self.directory)
        self.assertEqual(list_records(self.directory)["total"], 2)

    def test_invalid_tasks_never_trigger_network_or_registration(self):
        bad = ({"command": "shell", "source": "online"},
               {"command": "screen", "plan": EXAMPLES / "screen.json", "source": "online", "save": True},
               {"command": "screen", "plan": "-", "source": "online"},
               {"command": "screen", "source": "offline", "date_mode": "latest_close"},
               {"command": "analyze", "source": "online", "plan": EXAMPLES / "screen.json",
                "brief": FIXTURES / "analysis.json"},
               {"command": "validate", "source": "online", "plan": EXAMPLES / "screen.json",
                "strategies": [], "train_end": "2025-01-17", "end": "2025-01-16"})
        with patch("equity_agent_lab.periodic.launchd.schedule") as controller:
            for options in bad:
                with self.subTest(command=options["command"]), self.assertRaises(JobError):
                    schedule("enable", self.write(**options), at="16:00")
            controller.assert_not_called()
        self.assertFalse(self.directory.exists())

    def test_offline_null_is_never_treated_as_online(self):
        path = self.root / "empty.json"
        path.write_text("null")
        with self.assertRaisesRegex(JobError, "data"):
            run_job(self.write("screen", plan=EXAMPLES / "screen.json", data=path))
        with self.assertRaisesRegex(JobError, "disclosures"):
            run_job(self.write("analyze", plan=EXAMPLES / "screen.json", data=FIXTURES / "research.json",
                               brief=FIXTURES / "analysis.json", disclosures=path))

    def test_calendar_cutoff_is_shanghai_1530_and_never_invents_sessions(self):
        friday, monday = date(2025, 1, 17), date(2025, 1, 20)
        with patch("equity_agent_lab.periodic.runner.trading_days") as calendar:
            calendar.side_effect = lambda start, end: {d for d in (friday, monday) if start <= d <= end}
            self.assertEqual(latest_close(datetime(2025, 1, 20, 7, 29, tzinfo=timezone.utc)), friday)
            self.assertEqual(latest_close(datetime(2025, 1, 20, 7, 30, tzinfo=timezone.utc)), monday)
            self.assertEqual(latest_close(datetime(2025, 1, 19, 18, tzinfo=SHANGHAI)), friday)
            calendar.side_effect = None
            calendar.return_value = set()
            with self.assertRaisesRegex(JobError, "calendar"):
                run_job(EXAMPLES / "jobs/daily-screen.json")

    def test_rolling_screen_does_not_mutate_original_plan(self):
        original = (EXAMPLES / "screen.json").read_bytes()
        with patch("equity_agent_lab.periodic.runner.latest_close", return_value=date(2025, 1, 24)), \
                patch("equity_agent_lab.periodic.runner.screen", return_value={"ranking": []}) as compute:
            run_job(EXAMPLES / "jobs/daily-screen.json")
        effective = compute.call_args.args[0]
        self.assertEqual((effective["history_start"], effective["as_of"]), ("2024-12-26", "2025-01-24"))
        self.assertEqual((EXAMPLES / "screen.json").read_bytes(), original)

    def test_rolling_holdout_only_moves_the_end_not_selection_or_training(self):
        job = self.write("validate", source="online", plan=EXAMPLES / "screen.json", date_mode="latest_close",
                         strategies=[STRATEGY], train_end="2025-01-17")
        with patch("equity_agent_lab.periodic.runner.latest_close", return_value=date(2025, 1, 24)), \
                patch("equity_agent_lab.periodic.runner.validate", return_value={"ranking": []}) as compute:
            run_job(job)
        self.assertEqual(compute.call_args.args[0], read(EXAMPLES / "screen.json"))
        self.assertEqual(compute.call_args.kwargs["train_end"], "2025-01-17")
        self.assertEqual(compute.call_args.kwargs["end"], "2025-01-24")

    def test_rolling_follow_up_preserves_the_saved_selection(self):
        bundle = read(FIXTURES / "research.json")
        for history in bundle["histories"].values():
            history["source"] = "tencent"
        selection = screen(read(EXAMPLES / "screen.json"), bundle)
        file = save_research(selection, self.directory)
        job = self.write("analyze", source="online", selection=file, brief=EXAMPLES / "analysis-online.json",
                         date_mode="latest_close")
        with patch("equity_agent_lab.periodic.runner.latest_close", return_value=date(2026, 12, 15)), \
                patch("equity_agent_lab.periodic.runner.analyze", return_value={}) as compute:
            run_job(job)
        selected, brief = compute.call_args.args
        self.assertEqual(selected["as_of"], "2025-01-09")
        self.assertEqual(brief["as_of"], "2026-12-15")
        self.assertEqual(brief["period"], "2026-09-30")

    def test_online_backtest_and_price_summary_use_m1_and_preserve_gaps(self):
        history = read(FIXTURES / "backtest.json")
        options = {"symbol": history["symbol"], "start": "2025-01-06", "source": "online", "date_mode": "latest_close"}
        with patch("equity_agent_lab.periodic.runner.latest_close", return_value=date(2025, 1, 17)), \
                patch.object(market, "get_history", return_value=history) as fetch:
            result = run_job(self.write("backtest", strategy=STRATEGY, **options))
            self.assertEqual(result["metrics"]["net_profit"], 379.72)
            fetch.assert_called_once_with(history["symbol"], "2025-01-06", "2025-01-17")
            self.assertEqual(run_job(self.write("summarize", **options))["observations"], 10)
            history["missing_dates"] = ["2025-01-07"]
            with self.assertRaisesRegex(JobError, "summarize"):
                run_job(self.file)

    def test_history_rejects_ambiguous_ids_symlinks_and_corrupt_records(self):
        result = run_job(JOBS / "review.json", directory=self.directory)
        digest = result["run_sha256"]
        path, = self.directory.iterdir()
        other = self.directory / ("joint-review-v1-" + digest[:8] + "0" * 56 + ".json")
        other.symlink_to(path)
        with self.assertRaisesRegex(ValueError, "不唯一"):
            read_record(digest[:8], self.directory)
        with self.assertRaises(ValueError):
            read_record(other.stem[-64:], self.directory)
        self.assertEqual(list_records(self.directory)["invalid"], [other.name])
        result["companies"][0]["status"] = "tampered"
        path.write_text(json.dumps(result))
        with self.assertRaisesRegex(ValueError, "指纹"):
            read_record(digest, self.directory)
        self.assertEqual(list_records(self.directory)["total"], 0)
        link = self.root / "redirect"
        link.symlink_to(self.directory, target_is_directory=True)
        with self.assertRaises(ValueError):
            list_records(link)
        for wrong in ("../file", "1234567", "aaaaaaaaz", "01234567"):
            with self.assertRaises(ValueError):
                read_record(wrong, self.directory)

    def test_tampered_training_or_out_of_sample_results_are_detected(self):
        for stage in ("training", "out_of_sample"):
            directory = self.root / stage
            result = run_job(JOBS / "holdout.json", directory=directory)
            result[stage]["results"][0]["portfolio"]["return_pct"] = 123
            path, = directory.iterdir()
            path.write_text(json.dumps(result))
            with self.assertRaises(ValueError):
                read_record(result["run_sha256"], directory)
