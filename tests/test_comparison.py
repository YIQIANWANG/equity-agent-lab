"""Synthetic snapshots exercise the five saved summaries and the comparison boundary."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from equity_agent_lab.analysis import analyze
from equity_agent_lab.backtest import run_backtest
from equity_agent_lab.periodic.comparison import compare_results
from equity_agent_lab.research import screen, validate

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    return json.loads((ROOT / (name + ".json")).read_text(encoding="utf-8"))


def prices():
    return {"method": "close-summary-v1", "symbol": "600001.SH", "currency": "CNY", "source": "synthetic",
            "adjustment": "none", "start": "2025-01-06", "end": "2025-01-10", "input_sha256": "a" * 64,
            "observations": 5, "return_pct": 1.2, "max_drawdown_pct": 10}


class ComparisonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch("equity_agent_lab.market.common.urlopen", side_effect=AssertionError("offline")):
            strategy = load("examples/strategies/three-down")
            data = load("tests/fixtures/research")
            plan = load("examples/screen")
            cls.backtest = run_backtest(strategy, load("tests/fixtures/backtest"))
            cls.selection = screen(plan, data)
            cls.holdout = validate(plan, [strategy], train_end="2025-01-17", end="2025-01-24", data=data)
            cls.joint = analyze(cls.selection, load("tests/fixtures/analysis"), data=load("tests/fixtures/disclosures"))

    def test_price_direction_and_incompatible_bases(self):
        before = prices()
        after = dict(before, end="2025-01-13", observations=6, return_pct=1.1, input_sha256="b" * 64)
        diff = compare_results(before, after)
        self.assertEqual(diff["metrics"]["return_pct"], {"before": 1.2, "after": 1.1,
                                                        "delta": -0.1, "unit": "pp"})
        self.assertEqual(diff["dates"]["before"]["end"], before["end"])
        self.assertTrue(diff["warnings"] and diff["input_changed"])
        for change in ({"method": "daily-long-v1"}, {"symbol": "600002.SH"}, {"currency": "USD"},
                       {"adjustment": "forward"}, {"return_pct": float("inf")}, {"return_pct": True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                compare_results(before, dict(after, **change))

    def test_backtest_missing_is_not_zero_and_no_orders_or_curve(self):
        before = self.backtest
        after = deepcopy(before)
        after["strategy"]["version"] += 1
        after["metrics"].update(win_rate_pct=None, net_profit=0)
        after["orders"].append({"sensitive": "PRIVATE"})
        result = compare_results(before, after)
        self.assertTrue(result["warnings"])
        self.assertEqual(result["metrics"]["net_profit"]["delta"], -379.72)
        self.assertIsNone(result["metrics"]["win_rate_pct"]["delta"])
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertNotIn("equity_curve", result)

    def test_selection_tracks_rank_membership_and_evidence_by_symbol(self):
        before = self.selection
        after = deepcopy(before)
        a, b = before["selected"]
        c = "600519.SH"
        after["selected"] = [b, c]
        after["ranking"] = [{"symbol": b, "rank": 1}, {"symbol": c, "rank": 2}]
        after["run_sha256"] = "f" * 64
        after["evidence"][c]["history_sha256"] = "c" * 64
        after["unavailable"] = [{"symbol": a, "reason": "PRIVATE"}]
        result = compare_results(before, after)
        change = result["selection"]
        self.assertEqual(change["added"], [c])
        self.assertEqual(change["removed"], [a])
        self.assertTrue(change["inputs_changed"] and result["warnings"])
        self.assertEqual(change["evidence_changed"], [c])
        self.assertEqual(change["rank_changes"][b], {"before": 2, "after": 1})
        self.assertIsNone(change["rank_changes"][a]["after"])
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertNotIn("factors", json.dumps(result))

    def test_holdout_uses_test_metrics_and_checks_benchmark(self):
        before = self.holdout
        after = deepcopy(before)
        after["training"]["winner"]["version"] += 1
        result = after["out_of_sample"]["results"][0]
        result.update(excess_return_pp=3.1, information_ratio=None)
        result["portfolio"]["max_drawdown_pct"] = 1
        diff = compare_results(before, after)
        self.assertNotEqual(diff["winner"]["before"], diff["winner"]["after"])
        metrics = diff["out_of_sample"]
        self.assertEqual(metrics["excess_return_pp"]["after"], 3.1)
        self.assertEqual(metrics["max_drawdown_pct"]["after"], 1)
        self.assertIsNone(metrics["information_ratio"]["delta"])
        after["benchmark"] = "000905.SH"
        changed = compare_results(before, after)
        self.assertTrue(changed["warnings"])
        self.assertNotIn("excess_return_pp", changed["out_of_sample"])
        self.assertNotIn("tracking_error_pct", changed["out_of_sample"])

    def test_joint_company_diffs_and_safe_issue_totals(self):
        before = self.joint
        after = deepcopy(before)
        company = after["companies"][0]
        company["financials"]["metrics"]["profit_yoy_pct"] += 2
        old_id = company["disclosures"]["events"][0]["id"]
        company["disclosures"]["events"][0]["id"] = "99887766"
        company["valuation"]["scenarios"][1]["value_per_share"] += 1
        company["gaps"].append("PRIVATE")
        company["status"] = "partial"
        after["companies"][1]["conflicts"][0] = "PRIVATE"
        after["companies"].reverse()
        diff = compare_results(before, after)
        a, b = [c["symbol"] for c in before["companies"]]
        change = diff["companies"][a]
        self.assertEqual(change["status"]["after"], "partial")
        self.assertEqual(change["announcements"], {"added": ["99887766"], "removed": [old_id]})
        self.assertEqual(change["financials"]["profit_yoy_pct"]["delta"], 2)
        self.assertEqual(change["valuation"]["base"]["delta"], 1)
        self.assertEqual(change["gaps"]["added"], 1)
        self.assertEqual(diff["companies"][b]["conflicts"]["added"], 1)
        self.assertEqual(diff["companies"][b]["conflicts"]["delta"], 0)
        for key in ("PRIVATE", "locator", "url", "orders"):
            self.assertNotIn(key, json.dumps(diff, allow_nan=False))

    def test_changed_valuation_basis_or_missing_model(self):
        for field, value in (("model", "dcf"), ("currency", "USD"), ("ke_pct", 99), ("missing", None)):
            after = deepcopy(self.joint)
            company = after["companies"][0]
            if field == "model":
                company["valuation"]["model"] = value
            elif field == "missing":
                company["valuation"] = None
            else:
                company["valuation"]["assumptions"][field] = value
            row = compare_results(self.joint, after)["companies"][company["symbol"]]
            self.assertFalse(row["valuation"]["comparable"])
            self.assertNotIn("base", row["valuation"])
            self.assertTrue(row["warnings"])

    def test_peer_spread_requires_identical_members_and_scope(self):
        after = deepcopy(self.joint)
        company = after["companies"][0]
        code = company["symbol"]
        company["industry"]["comparisons"]["profit_yoy_pct"]["spread_pp"] += 2
        diff = compare_results(self.joint, after)["companies"][code]
        self.assertEqual(diff["industry_spread_pp"]["profit_yoy_pct"]["delta"], 2)
        company["industry"]["scope"] = "不同口径"
        self.assertFalse(compare_results(self.joint, after)["companies"][code]["industry_spread_pp"])

    def test_synthetic_and_live_market_results_cannot_be_compared(self):
        with self.assertRaises(ValueError):
            compare_results(prices(), dict(prices(), source="tencent"))
        after = deepcopy(self.selection)
        for inputs in after["evidence"].values():
            inputs["source"] = "tencent"
        with self.assertRaises(ValueError):
            compare_results(self.selection, after)

    def test_changed_financial_period_and_synthetic_flag(self):
        after = dict(self.joint, period="2024-12-31")
        diff = compare_results(self.joint, after)
        self.assertTrue(diff["warnings"])
        self.assertTrue(all(not c["financials"] for c in diff["companies"].values()))
        self.assertTrue(all(not c["valuation"]["comparable"] for c in diff["companies"].values()))
        with self.assertRaises(ValueError):
            compare_results(self.joint, dict(after, synthetic=False))

    def test_missing_index_cannot_infer_announcement_removal(self):
        after = deepcopy(self.joint)
        company = after["companies"][0]
        index = company["disclosures"]
        index.pop("source")
        index.update(events=[], gaps=["PRIVATE"])
        row = compare_results(self.joint, after)["companies"][company["symbol"]]
        self.assertIsNone(row["announcements"]["removed"])
        self.assertTrue(row["warnings"])
        self.assertNotIn("PRIVATE", json.dumps(row))

    def test_malformed_identifiers_never_leak_into_diff(self):
        after = deepcopy(self.joint)
        after["companies"][0]["disclosures"]["events"][0]["id"] = "PRIVATE"
        with self.assertRaises(ValueError) as error:
            compare_results(self.joint, after)
        self.assertNotIn("PRIVATE", str(error.exception))
