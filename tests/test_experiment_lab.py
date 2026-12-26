"""Independent checks for preflight, the locked holdout and cost stress."""
import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path
from unittest.mock import patch

from equity_agent_lab import market
from equity_agent_lab.backtest.data import fingerprint
from equity_agent_lab.providers import read_json
from equity_agent_lab.research import lab, validate

ROOT = Path(__file__).resolve().parents[1]
A, B, C = "600036.SH", "000001.SZ", "600519.SH"
AS_OF, TRAIN, END = "2025-01-09", "2025-01-17", "2025-01-24"


def candidate(name):
    spec = read_json(ROOT / f"examples/strategies/{name}.json", float)
    return dict(spec, id=fingerprint(["strategy", spec["name"], spec["version"]]))


class ExperimentLab(unittest.TestCase):
    def setUp(self):
        network = patch.object(market.common, "urlopen", side_effect=AssertionError("offline"))
        network.start()
        self.addCleanup(network.stop)
        self.data = read_json(ROOT / "tests/fixtures/research.json")
        self.index = self.data["benchmark"]
        self.histories = self.data["histories"]
        self.strategies = [candidate("one-down"), candidate("three-down")]
        self.plan = read_json(ROOT / "examples/screen.json", float)
        self.config = {"source": "sample", "strategies": self.strategies, "plan": self.plan,
                       "benchmark": "000300.SH", "train_end": TRAIN, "end": END, "extra_bps": 10}

    def preview(self, **changes):
        return lab.preflight(dict(self.config, **changes), data=self.data)

    def baseline(self):
        specs = [{k: v for k, v in row.items() if k != "id"} for row in self.strategies]
        return validate(self.plan, specs, train_end=TRAIN, end=END, data=self.data)

    def test_preflight_freezes_settings_and_only_needs_the_selection_window(self):
        preview = self.preview()
        self.assertEqual(preview["selected"], [A, B])
        self.assertEqual((preview["train_start"], preview["train_sessions"]), ("2025-01-10", 6))
        self.assertEqual((preview["test_start"], preview["test_sessions"]), ("2025-01-20", 5))
        self.assertNotIn("result", preview)
        self.assertEqual(preview["id"], fingerprint(["lab-v1", preview["config"], preview["selection_sha256"],
                                                   preview["calendar_sha256"], preview["anchor_sha256"]]))
        self.assertEqual(self.preview(strategies=self.strategies[::-1]), preview)
        self.assertNotEqual(self.preview(extra_bps=20)["id"], preview["id"])
        self.assertNotEqual(self.preview(train_end="2025-01-16")["id"], preview["id"])
        # The exchange calendar is known, but the future observations need not exist yet.
        for history in [self.index, *self.histories.values()]:
            history["data"] = [r for r in history["data"] if r["date"] <= AS_OF]
        self.assertEqual(self.preview(), preview)
        self.strategies[0]["entry"]["consecutive_down"] = 5
        self.assertEqual(preview["config"]["strategies"][0]["entry"]["consecutive_down"], 1)

    def test_online_preflight_never_requests_later_quotes(self):
        sessions = {date.fromisoformat(s) for s in self.data["sessions"]}

        def fetch(code, start, end, *, sessions):
            self.assertLessEqual(end, AS_OF)
            index = code == self.index["symbol"]
            raw = self.index if index else self.histories[code]
            return dict(raw, source="csindex" if index else "tencent",
                        data=[r for r in raw["data"] if start <= r["date"] <= end])

        with patch("equity_agent_lab.research.inputs.trading_days", return_value=sessions), \
                patch.object(market, "get_history", side_effect=fetch), \
                patch.object(market, "get_benchmark", side_effect=fetch):
            preview = lab.preflight(dict(self.config, source="online"))
        self.assertEqual(preview["selected"], [A, B])

    def test_invalid_window_granularity_provenance_and_costs_stop_preflight(self):
        with self.assertRaises(ValueError):
            lab.preflight(self.config)  # A missing sample never becomes a live request.
        for fields in [{"train_end": AS_OF}, {"train_end": END}, {"train_end": "2025-01-18"},
                       {"end": "2025-01-25"}, {"benchmark": "000905.SH"}]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.preview(**fields)
        for row, changes in [(self.plan["universe"], {"known_on": TRAIN}),
                             (self.histories[A], {"adjustment": "qfq"}),
                             (self.histories[A], {"interval": "week"}),
                             (self.histories[C], {"source": "tencent"}),
                             (self.index, {"frequency": "1m"}),
                             (self.index, {"source": "csindex"}),
                             (self.index, {"data": self.index["data"][1:]}),
                             (self.histories[A]["data"][2], {"date": AS_OF + " 09:32"}),
                             (self.strategies[0], {"position_pct": 0.05})]:
            with self.subTest(changes=list(changes)), patch.dict(row, changes), self.assertRaises(ValueError):
                self.preview()
        for strategy in self.strategies:
            strategy["costs"]["slippage_bps"] = 9990
        with self.assertRaises(ValueError):
            self.preview(extra_bps=10)

    def test_preflight_requires_identifiable_strategy_versions(self):
        missing = dict(self.strategies[0])
        del missing["id"]
        for row in [missing, dict(missing, id="not-an-id"), dict(self.strategies[0], version=2)]:
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.preview(strategies=[row])

    def test_financials_must_be_observable_on_selection_and_match_the_sample(self):
        self.plan.update(report_period="2023-12-31", filters={"pe": {"max": 10}})
        reports = self.data["financials"] = {
            code: {"kind": "financials", "symbol": code, "market": code[-2:],
                   "source": "synthetic", "currency": "CNY", "timezone": "Asia/Shanghai",
                   "report": "RPT_F10_FINANCE_MAINFINADATA", "period": "2023-12-31",
                   "as_of": AS_OF, "notice_date": "2024-04-20", "update_date": "2024-05-09",
                   "data": {"basic_eps": {"field": "EPSJB", "unit": "CNY/股", "value": 2}}}
            for code in self.histories
        }
        self.assertEqual(self.preview()["selected"], [A, B])
        for changed in [{"update_date": TRAIN}, {"notice_date": AS_OF}, {"source": "eastmoney"}]:
            with self.subTest(changed=changed), patch.dict(reports[C], changed), self.assertRaises(ValueError):
                self.preview()

    def test_minimum_lot_at_selection_close_is_only_a_warning(self):
        tiny = dict(self.strategies[0], initial_cash=100)
        preview = self.preview(strategies=[tiny])
        self.assertTrue(any(check["level"] == "warning" for check in preview["checks"]))

    def test_drift_detects_revised_excluded_member_anchor_calendar_and_parameters(self):
        preview = self.preview()
        # An excluded stock remains evidence even when the shortlist is unchanged.
        for row, changes in [(self.histories[C]["data"][2], {"volume_lots": 1001}),
                             (self.index["data"][0], {"close": 101}),
                             (self.data, {"sessions": [d for d in self.data["sessions"] if d != "2025-01-15"]})]:
            with self.subTest(changes=list(changes)), patch.dict(row, changes):
                self.assertEqual(self.preview()["selected"], preview["selected"])
                with self.assertRaises(lab.DriftError):
                    lab.run(preview, data=self.data)
        altered = deepcopy(preview)
        altered["config"]["extra_bps"] = 30
        with self.assertRaises(ValueError):
            lab.run(altered, data=self.data)

    def test_baseline_matches_existing_holdout_and_later_prices_do_not_change_the_winner(self):
        self.strategies.append(candidate("component-demo"))
        preview = self.preview()
        original = deepcopy(preview)
        result = lab.run(preview, data=self.data)
        baseline = self.baseline()
        self.assertEqual(result["run_sha256"], baseline["run_sha256"])
        self.assertEqual(result["frozen_sha256"], baseline["training"]["frozen_sha256"])
        self.assertEqual(result["winner"], baseline["training"]["winner"])
        self.assertEqual(len(result["training"]), 3)
        normal, stress = result["scenarios"]
        self.assertEqual((normal["extra_bps"], stress["extra_bps"]), (0, 10))
        self.assertEqual((normal["return_pct"], stress["return_pct"]), (0.4548, 0.4348))
        self.assertEqual((normal["fees"], normal["slippage"], stress["slippage"]), (5.04, 4, 8))
        self.assertEqual(normal["excess_return_pp"], 2.434998)
        self.histories[A]["data"][-1]["close"] = 10.51
        self.index["data"][-1]["close"] = 110
        revised = lab.run(preview, data=self.data)
        for field in ("winner", "training", "frozen_sha256"):
            self.assertEqual(revised[field], result[field])
        self.assertNotEqual(revised["run_sha256"], result["run_sha256"])
        self.assertNotEqual(revised["scenarios"], result["scenarios"])
        self.assertEqual(original, preview)

    def test_stress_recomputes_affordability_without_reselecting_the_winner(self):
        for spec in self.strategies:
            spec["initial_cash"] = 2079
        preview = self.preview(extra_bps=500)
        result = lab.run(preview, data=self.data)
        normal, stress = result["scenarios"]
        # A 1039.50 budget buys 100 shares at 10.31 plus fees, but none at 10.83.
        self.assertEqual((normal["fills"], stress["fills"], stress["rejections"]), (1, 0, 2))
        self.assertEqual((stress["return_pct"], stress["fees"], stress["slippage"]), (0, 0, 0))
        self.assertEqual([normal["name"], stress["name"]], ["three-down"] * 2)
        for spec in self.strategies:
            spec["costs"]["slippage_bps"] += 500
        # Selecting again with stressed costs would switch to a different winner.
        self.assertEqual(self.baseline()["training"]["winner"]["name"], "one-down")

    def test_regimes_use_the_previous_session_including_the_training_boundary(self):
        result = lab.run(self.preview(), data=self.data)
        rows = {r["kind"]: r for r in result["regimes"]}
        # The first three holdout days follow declines. The last two follow rises.
        self.assertEqual([rows[k]["days"] for k in ("down", "up", "flat")], [3, 2, 0])
        self.assertAlmostEqual(rows["down"]["benchmark_pct"], (98 / 101 - 1) * 100, places=5)
        self.assertEqual(rows["up"]["return_pct"], 0.4548)
        for key in ("return_pct", "benchmark_pct", "excess_return_pp"):
            self.assertIsNone(rows["flat"][key])

    def test_regime_endpoints_and_noncontiguous_compounding(self):
        # Previous daily moves of exactly +/-0.5% belong to the flat group.
        for row, close in zip(self.index["data"][-7:], [100, 100.5, 100, 99.5, 100, 99.5, 102]):
            row["close"] = close
        result = lab.run(self.preview(), data=self.data)
        rows = {r["kind"]: r for r in result["regimes"]}
        self.assertEqual([rows[k]["days"] for k in ("down", "up", "flat")], [0, 1, 4])
        # Jan 20-22 and Jan 24 share a regime. Do not bridge across Jan 23.
        self.assertAlmostEqual(rows["flat"]["benchmark_pct"], (100 / 100.5 * 102 / 99.5 - 1) * 100, places=5)
        self.assertAlmostEqual(rows["flat"]["return_pct"], (20090.96 / 19990.96 - 1) * 100, places=5)
        self.assertEqual(rows["up"]["return_pct"], -0.0452)
