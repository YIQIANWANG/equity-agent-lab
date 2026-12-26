"""Exercise the workbench's M5 screen path without a network or task files."""
import json
import tempfile
import unittest
from copy import deepcopy
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from equity_agent_lab import market, storage
from equity_agent_lab.periodic import read_record
from equity_agent_lab.periodic.runner import JobError
from equity_agent_lab.research import inputs, screen
from equity_agent_lab.workbench import screening
from equity_agent_lab.workbench.store import Store

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
DAY = date(2025, 1, 9)


def execute(store, plan, window_days, day):
    return screening.publish(store, screening.compute(plan, window_days, day))


class ScreeningTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.results = self.store.root / "data/results"
        self.demo = json.loads((Path(__file__).resolve().parent / "fixtures/research.json").read_text(encoding="utf-8"))
        for history in self.demo["histories"].values():
            history["source"] = "tencent"
        self.plan = json.loads((EXAMPLES / "screen.json").read_text(encoding="utf-8"))
        self.sessions = {date.fromisoformat(d) for d in self.demo["sessions"]}

        def calendar(start, end):
            return {d for d in self.sessions if start <= d <= end}

        def history(symbol, start, end, *, sessions):
            self.assertEqual(sessions, calendar(date.fromisoformat(start), date.fromisoformat(end)))
            h = self.demo["histories"][symbol]
            return {**h, "start": start, "end": end,
                    "data": [r for r in h["data"] if start <= r["date"] <= end]}

        self.calendar = self.mock(market, "trading_days", calendar)
        self.mock(inputs, "trading_days", calendar)
        self.history = self.mock(market, "get_history", history)
        self.mock(market.common, "urlopen", AssertionError("offline"))
        self.mock(storage.Path, "cwd", lambda: self.store.root)

    def mock(self, owner, name, effect):
        target = patch.object(owner, name, side_effect=effect)
        self.addCleanup(target.stop)
        return target.start()

    def test_dated_screen_matches_m3_and_only_saves_the_m5_projection(self):
        expected = screen(self.plan, self.demo)
        saved_plan = dict(self.plan, as_of="2025-01-08", history_start="2024-12-20")
        original = deepcopy(saved_plan)
        digest = execute(self.store, saved_plan, 4, DAY)
        self.assertEqual(saved_plan, original)
        self.assertEqual(digest, expected["run_sha256"])
        self.assertEqual(read_record(digest, self.results), storage.research_record(expected))
        self.assertEqual(execute(self.store, saved_plan, 4, DAY), digest)
        path, = self.results.iterdir()
        self.assertEqual(path.name, "screen-v1-" + digest + ".json")
        saved = path.read_text(encoding="utf-8")
        for key in ("histories", "factors", "volume_lots", "open", "close", "financials", "data"):
            self.assertNotIn('"' + key + '"', saved)
        self.assertEqual(self.store.all("screen"), [])

    def test_invalid_config_and_future_date_never_fetch_or_open_a_user_file(self):
        for plan in ("../../arbitrary.json", dict(self.plan, data=self.demo),
                     dict(self.plan, file="/tmp/untrusted"), dict(self.plan, top_n=True),
                     dict(self.plan, universe=dict(self.plan["universe"], histories={}))):
            with self.assertRaises(ValueError):
                execute(self.store, plan, 4, DAY)
        for window in (False, 1, 4.0, "4", 10**20):
            with self.assertRaises(ValueError):
                screening.check(self.plan, window)
        with self.assertRaises(ValueError):
            execute(self.store, self.plan, 4, date(2999, 1, 1))
        self.calendar.assert_not_called()
        self.history.assert_not_called()
        self.assertFalse(self.results.exists())

    def test_holiday_is_skipped_but_calendar_failure_and_open_session_are_not(self):
        self.assertIsNone(execute(self.store, self.plan, 4, date(2025, 1, 11)))
        with patch.object(screening, "datetime") as clock:
            clock.now.return_value = datetime(2025, 1, 9, 15, 29, tzinfo=market.SHANGHAI)
            with self.assertRaisesRegex(ValueError, "收盘"):
                execute(self.store, self.plan, 4, DAY)
        self.calendar.side_effect = market.DataError("日历不可用")
        with self.assertRaises(market.DataError):
            execute(self.store, self.plan, 4, DAY)
        self.history.assert_not_called()
        self.assertFalse(self.results.exists())

    def test_missing_evidence_even_for_excluded_member_blocks_publication(self):
        self.demo["histories"]["600519.SH"]["data"].pop()
        with self.assertRaisesRegex(JobError, "缺证"):
            execute(self.store, self.plan, 4, DAY)
        self.assertFalse(self.results.exists())

    def test_a_complete_screen_with_no_matches_is_a_valid_record(self):
        self.plan["filters"] = {"momentum_pct": {"min": 1000}}
        digest = execute(self.store, self.plan, 4, DAY)
        result = read_record(digest, self.results)
        self.assertEqual(result["selected"], [])
        self.assertEqual(result["unavailable"], [])
        self.assertEqual(len(result["excluded"]), 3)
