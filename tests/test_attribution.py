"""M23 offline checks for observable closes, exact alignment and price-index attribution."""
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import localcontext
from pathlib import Path
from unittest.mock import patch

from equity_agent_lab import market
from equity_agent_lab.providers import read_json
from equity_agent_lab.research.attribution import compare


SAMPLES = Path(__file__).resolve().parents[1] / "examples"
START = datetime(2025, 1, 6, 6, 59, 59, 999999, tzinfo=timezone.utc)
DUE = date(2025, 1, 17)
NOW = datetime(2025, 1, 17, 7, 30, tzinfo=timezone.utc)


class Attribution(unittest.TestCase):
    def setUp(self):
        self.stock = read_json(SAMPLES / "backtest.json")
        self.index = read_json(SAMPLES / "component-index.json")
        self.dates = [r["date"] for r in self.stock["data"]]
        self.days = {date.fromisoformat(d) for d in self.dates}
        self.calendar = self.mock(market, "trading_days", return_value=self.days)
        self.history = self.mock(market, "get_history", return_value=self.stock)
        self.benchmark = self.mock(market, "get_benchmark", return_value=self.index)
        self.mock(market.common, "urlopen", side_effect=AssertionError("unexpected network request"))

    def mock(self, obj, name, **kwargs):
        item = patch.object(obj, name, **kwargs)
        self.addCleanup(item.stop)
        return item.start()

    def test_unrounded_excess_and_only_summary_leaves_comparison(self):
        with localcontext() as ctx:
            ctx.prec = 4
            result, dates = compare("sh600001", START, DUE, NOW)
        self.assertEqual(dates, self.dates)
        self.assertRegex(result["input_sha256"], r"^[a-f0-9]{64}$")
        self.assertEqual(result, dict(symbol="600001.SH", benchmark="000300.SH", start=dates[0], end=dates[-1],
                                      sessions=10, source="synthetic", benchmark_source="synthetic", synthetic=True,
                                      stock_pct=3.773585, benchmark_pct=3.061224, excess_pp=0.71236,
                                      has_dividend=False, input_sha256=result["input_sha256"]))
        self.calendar.assert_called_once_with(date(2025, 1, 6), DUE)
        self.history.assert_called_once_with("600001.SH", dates[0], dates[-1], sessions=self.days)
        self.benchmark.assert_called_once_with("000300.SH", dates[0], dates[-1], sessions=self.days)

    def test_at_close_skips_that_session_and_due_weekend_uses_prior_close(self):
        self.days.remove(date(2025, 1, 6))
        self.stock["data"].pop(0)
        self.index["data"].pop(0)
        due = date(2025, 1, 19)
        result, days = compare("600001", START + timedelta(microseconds=1), due, NOW + timedelta(days=3))
        self.calendar.assert_called_once_with(date(2025, 1, 7), due)
        self.assertEqual((result["start"], result["end"], days), ("2025-01-07", "2025-01-17", self.dates[1:]))
        self.history.assert_called_once_with("600001.SH", "2025-01-07", "2025-01-17", sessions=self.days)
        self.benchmark.assert_called_once_with("000300.SH", "2025-01-07", "2025-01-17", sessions=self.days)

    def test_future_naive_short_and_unpublished_windows_never_query(self):
        for args in [(START, DUE, NOW - timedelta(microseconds=1)), (START, DUE + timedelta(days=1), NOW),
                     (START.replace(tzinfo=None), DUE, NOW), (START, DUE, NOW.replace(tzinfo=None)),
                     (NOW, DUE, NOW), (START, NOW, NOW), (NOW + timedelta(days=1), DUE, NOW)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                compare("600001", *args)
        self.calendar.assert_not_called()

    def test_calendar_is_not_inferred_or_silently_truncated(self):
        for days in (set(), {DUE}, list(self.days), self.days | {NOW}, self.days | {date(2025, 1, 11)},
                     self.days | {date(2025, 1, 3)}, self.days | {date(2025, 1, 20)}):
            self.calendar.return_value = days
            with self.subTest(days=days), self.assertRaises(ValueError):
                compare("600001", START, DUE, NOW)
        self.history.assert_not_called()
        self.benchmark.assert_not_called()

    def test_cash_is_flagged_after_anchor_but_never_credited_to_price_move(self):
        original, _ = compare("600001", START, DUE, NOW)
        for index, flagged in ((0, False), (4, True), (-1, True)):
            with patch.dict(self.stock["data"][index], cash_dividend=.05):
                current, _ = compare("600001", START, DUE, NOW)
                self.assertEqual(current["has_dividend"], flagged)
                self.assertEqual(current["stock_pct"], original["stock_pct"])
                self.assertNotEqual(current["input_sha256"], original["input_sha256"])
        with patch.dict(self.index["data"][3], close=102):
            updated, _ = compare("600001", START, DUE, NOW)
            self.assertNotEqual(updated["input_sha256"], original["input_sha256"])
        with patch.dict(self.stock, source="tencent", adjustment_evidence="day"), \
                patch.dict(self.index, source="csindex"):
            real, _ = compare("600001", START, DUE, NOW)
            self.assertFalse(real["synthetic"])
            self.assertNotEqual(real["input_sha256"], original["input_sha256"])

    def test_zero_volume_is_neither_an_anchor_nor_an_end_price(self):
        for i in (0, -1):
            price = self.stock["data"][i - 1]["close"]
            with patch.dict(self.stock["data"][i], volume_lots=0, open=price, high=price, low=price, close=price), \
                    self.assertRaisesRegex(ValueError, "首尾"):
                compare("600001", START, DUE, NOW)

    def test_rejects_wrong_sources_granularity_actions_missing_rows_and_bad_prices(self):
        for row, changes in [
                (self.stock, dict(source="tencent")), (self.stock, dict(source="eastmoney")),
                (self.index, dict(source="csindex")), (self.stock, dict(symbol="600002.SH")),
                (self.index, dict(symbol="000905.SH")), (self.index, dict(kind="history")),
                (self.index, dict(currency="USD")), (self.index, dict(timezone="UTC")),
                (self.stock, dict(adjustment="forward")), (self.stock, dict(adjustment_evidence="qfqday")),
                (self.stock, dict(missing_dates=[self.dates[1]])), (self.index, dict(truncated=True)),
                (self.stock, dict(interval="week")), (self.index, dict(granularity="minute")),
                (self.stock["data"][2], dict(unsupported_action=True)),
                (self.stock, dict(data=self.stock["data"][:-1])), (self.index, dict(data=self.index["data"][1:])),
                (self.index["data"][1], dict(date=self.dates[0])), (self.stock["data"][2], dict(close=10.201)),
                (self.index["data"][2], dict(close=True)), (self.index["data"][3], dict(close=0)),
                (self.index["data"][4], dict(close=float("nan"))), (self.index["data"][5], dict(close=-10))]:
            with self.subTest(changes=changes), patch.dict(row, changes), self.assertRaises(ValueError):
                compare("600001", START, DUE, NOW)

    def test_untrusted_source_errors_are_not_reflected(self):
        for mock in (self.calendar, self.history, self.benchmark):
            mock.side_effect = ValueError("private-fixture")
            with self.assertRaises(ValueError) as raised:
                compare("600001", START, DUE, NOW)
            self.assertNotIn("private-fixture", str(raised.exception))
            mock.side_effect = None
