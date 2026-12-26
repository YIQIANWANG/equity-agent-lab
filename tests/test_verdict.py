"""Offline replay of opinion deadlines on a synthetic exchange calendar."""
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from equity_agent_lab import market
from equity_agent_lab.workbench import verdict

START = "2025-03-07"
MA = {"kind": "ma", "direction": "up", "period": 2, "trigger_by": "2025-03-21", "horizon": 5}
BREAK = {"kind": "breakout", "direction": "down", "threshold": 10, "trigger_by": "2025-03-21", "horizon": 2}
FIN = {"kind": "financial", "metric": "net_profit_parent", "period": "2025-03-31",
       "threshold": -10, "direction": "up", "trigger_by": "2025-04-30"}


def stamp(day, tm="16:00"):
    return datetime.fromisoformat(day + "T" + tm).replace(tzinfo=market.SHANGHAI)


def sessions(left, right):
    days = [left + timedelta(days=i) for i in range((right - left).days + 1)]
    return {d for d in days if d.weekday() < 5}


class VerdictTests(unittest.TestCase):
    def setUp(self):
        for name in ("trading_days", "get_history", "get_financials"):
            method = patch.object(market, name)
            setattr(self, name, method.start())
            self.addCleanup(method.stop)
        self.trading_days.side_effect = sessions

    def replay(self, closes, rule=MA, now="2025-03-21"):
        def history(symbol, first, last, *, sessions):
            self.assertLessEqual(last, now)
            data = [{"date": day.isoformat(), "close": price, "volume_lots": 100}
                    for day, price in zip(sorted(sessions), closes) if price is not None]
            return {"symbol": symbol, "adjustment": "none", "source": "tencent", "data": data[::-1]}

        self.get_history.side_effect = history
        return verdict.evaluate("600519.SH", START, rule, now=stamp(now))

    def test_first_invalidation_precedes_later_trigger_and_later_missing_rows(self):
        result = self.replay([10, 10, 9, 11, 12, 11, 10, 9, 8, 7, 6, 9], now="2025-04-16")
        self.assertEqual(result["status"], "提前失效")
        self.assertEqual(result["triggered_on"], "2025-03-11")
        self.assertEqual(result["closed_on"], "2025-03-13")
        self.assertEqual(result["due_on"], result["closed_on"])
        self.assertNotIn("data", result)
        self.assertTrue(result["done"])

    def test_replay_uses_closed_sessions_and_exact_equality(self):
        result = verdict.evaluate("600519.SH", START, MA, now=stamp("2025-03-10", "15:29"))
        self.assertEqual(result["status"], "观察中")
        self.get_history.assert_not_called()
        partial = self.replay([10, 10, 11], now="2025-03-10")
        self.assertEqual((partial["status"], partial["due_on"]), ("已触发", "2025-03-17"))
        self.assertFalse(partial["done"])
        for price, expected in [(12, "验证通过"), (11, "验证未通过"), (10, "提前失效")]:
            with self.subTest(price=price):
                result = self.replay([10, 10, 11, 11, 11, 11, 11, price], now="2025-03-17")
                self.assertEqual((result["status"], result["closed_on"]), (expected, "2025-03-17"))

    def test_inclusive_breakdown_deadline_and_no_false_cross(self):
        rule = dict(BREAK, trigger_by="2025-03-11")
        self.assertEqual(self.replay([9, 9, 8], rule)["status"], "到期未触发")
        result = self.replay([11, 10, 9, 10, 8], rule)
        self.assertEqual(result["status"], "验证通过")
        self.assertEqual(result["triggered_on"], "2025-03-11")
        self.assertEqual(result["closed_on"], "2025-03-13")

    def test_gap_prevents_later_trigger_until_resolved(self):
        result = self.replay([10, 10, None, 11, 9])
        self.assertEqual((result["status"], result["due_on"]), ("待补证", "2025-03-28"))
        self.assertNotIn("triggered_on", result)
        self.assertEqual(self.replay([10, 10, None], now="2025-03-29")["status"], "无法判定")
        partial = self.replay([10, 10, 11, None], now="2025-03-11")
        self.assertEqual(partial["due_on"], "2025-03-24")
        self.assertIn("triggered_on", partial)
        self.trading_days.side_effect = market.DataError("源不可用")
        self.assertEqual(self.replay([], now="2025-03-29")["status"], "无法判定")

    def test_triggered_review_deadline_survives_repeated_outages(self):
        rule = dict(MA, trigger_by="2025-03-10", horizon=10)
        state = self.replay([10, 10, 11], rule, now="2025-03-10")
        self.assertEqual(state["due_on"], "2025-03-24")
        self.trading_days.side_effect = market.DataError("日历不可用")
        for day, status in [("2025-03-19", "待补证"), ("2025-03-31", "待补证"), ("2025-04-01", "无法判定")]:
            state = verdict.evaluate("600519.SH", START, rule, now=stamp(day), previous=state)
            self.assertEqual(state["triggered_on"], "2025-03-10")
            self.assertEqual((state["status"], state["due_on"]), (status, "2025-03-31"))

    def test_no_future_calendar_needed_to_invalidate(self):
        def calendar(left, right):
            if right > date(2025, 3, 11):
                raise market.DataError("未来日历不可用")
            return sessions(left, right)

        self.trading_days.side_effect = calendar
        result = self.replay([10, 10, 11, 9], now="2025-03-11")
        self.assertEqual(result["status"], "提前失效")

    def test_financial_disclosures_obey_publication_and_revision_cutoff(self):
        def run(day):
            return verdict.evaluate("600519.SH", START, FIN, now=stamp(day))
        data = {"net_profit_parent": {"value": -8, "unit": "CNY"}}
        report = {"symbol": "600519.SH", "period": "2025-03-31", "notice_date": "2025-04-15",
                  "update_date": "2025-04-15", "data": data}
        self.get_financials.return_value = report
        self.assertEqual(run("2025-04-15")["status"], "观察中")
        self.get_financials.assert_called_once_with("600519.SH", "2025-03-31", "2025-04-14")
        self.assertEqual(run("2025-04-16")["status"], "验证通过")
        data["net_profit_parent"]["value"] = -10
        self.assertEqual(run("2025-05-05")["status"], "验证未通过")
        self.get_financials.assert_called_with("600519.SH", "2025-03-31", "2025-04-30")
        report["update_date"] = "2025-05-01"
        self.assertEqual(run("2025-05-05")["status"], "待补证")
        self.assertEqual(run("2025-05-09")["status"], "无法判定")

    def test_schema_strict_and_human_readable(self):
        for rule in [MA, BREAK, FIN]:
            self.assertEqual(verdict.normalize(rule, START), rule)
            self.assertIn(rule["trigger_by"], verdict.describe(rule))
        for rule in [None, {}, dict(MA, period=True), dict(MA, period=1), dict(MA, horizon=61),
                     dict(MA, direction="arbitrary"), dict(MA, threshold=9), dict(BREAK, threshold=0),
                     dict(BREAK, threshold=float("inf")), dict(FIN, metric="roe"), dict(FIN, threshold=False),
                     dict(FIN, period=START), dict(FIN, period="2025-06-30"), dict(MA, trigger_by=START),
                     dict(MA, trigger_by="2026-04-09"), dict(MA, trigger_by="20250314")]:
            with self.subTest(rule=rule), self.assertRaises(ValueError):
                verdict.normalize(rule, START)
