"""Point-in-time universe, train/test isolation, and M1 integration on synthetic data."""

import json
import unittest
from copy import deepcopy
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from equity_agent_lab import market
from equity_agent_lab.research import screen, validate
from equity_agent_lab.research.inputs import Inputs
from equity_agent_lab.research.performance import score_performance


ROOT = Path(__file__).resolve().parents[1]
A, B, C = "600036.SH", "000001.SZ", "600519.SH"
AS_OF, TRAIN, END = "2025-01-09", "2025-01-17", "2025-01-24"


def read(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.plan = read("examples/screen.json")
        self.bundle = read("tests/fixtures/research.json")
        self.strategies = [read(f"strategies/{name}-down.json") for name in ("one", "three")]
        self.histories = self.bundle["histories"]
        self.universe = self.plan["universe"]
        network = patch("equity_agent_lab.market.common.urlopen", side_effect=AssertionError("offline"))
        network.start()
        self.addCleanup(network.stop)

    def validate(self, **options):
        args = {"train_end": TRAIN, "end": END, "data": self.bundle, **options}
        return validate(self.plan, self.strategies, **args)

    def test_membership_and_ranking_are_point_in_time(self):
        original = screen(self.plan, self.bundle)
        self.assertEqual(original["selected"], [A, B])
        self.assertEqual(original["excluded"], [
            {"symbol": C, "reason": "threshold", "failed": ["momentum_pct"]}])
        self.universe["members"][0]["until"] = "2025-01-10"
        self.universe["members"].extend([
            {"symbol": "000002.SZ", "since": "2025-01-10"},
            {"symbol": "600001.SH", "since": "2024-01-02", "delisted_on": AS_OF},
            {"symbol": "600002.SH", "since": "2024-01-02", "until": AS_OF},
        ])
        self.universe["members"].reverse()
        self.assertEqual(original, screen(self.plan, self.bundle))
        self.assertIn(A, self.validate()["out_of_sample"]["inputs"])

    def test_inclusive_filters_stable_ties_and_top_n(self):
        self.plan.update(top_n=1, lookback=2, filters={"momentum_pct": {"min": 0, "max": 0}})
        self.histories[A] = {**self.histories[B], "symbol": A, "market": "SH"}
        result = screen(self.plan, self.bundle)
        self.assertEqual([r["symbol"] for r in result["ranking"]], [B, A])
        self.assertEqual(result["selected"], [B])
        self.plan["filters"] = {}
        self.plan["rank_by"][0]["order"] = "desc"
        self.assertEqual(screen(self.plan, self.bundle)["selected"], [C])

    def test_invalid_plans_fail_before_any_queries(self):
        for patch_plan in (
            {"schema_version": True}, {"lookback": 1}, {"top_n": 4}, {"typo": 0},
            {"rank_by": self.plan["rank_by"] * 2}, {"filters": {"unknown": {"min": 1}}},
            {"filters": {"pe": {"min": 1}}, "report_period": "2024-09-30"},
            {"filters": {"momentum_pct": {"min": 2, "max": 1}}},
            {"filters": {"momentum_pct": {"max": float("nan")}}},
            {"universe": {**self.universe, "known_on": TRAIN}},
            {"universe": {**self.universe, "expected_count": 4}},
            {"universe": {**self.universe, "members": self.universe["members"] +
                          [{"symbol": "sh600036", "since": AS_OF}]}},
        ):
            with self.subTest(plan=patch_plan), self.assertRaises(ValueError):
                screen({**self.plan, **patch_plan})

    def test_missing_member_cannot_be_dropped_even_if_it_would_not_rank(self):
        del self.histories[C]
        partial = screen(self.plan, self.bundle)
        self.assertEqual(partial["selected"], [A, B])
        self.assertEqual(partial["unavailable"][0]["symbol"], C)
        with self.assertRaisesRegex(ValueError, C):
            self.validate()

    def test_delisting_and_unexplained_gaps_stop_the_run(self):
        member = self.universe["members"][0]
        before = screen(self.plan, self.bundle)
        member["delisted_on"] = END
        self.assertEqual(before, screen(self.plan, self.bundle))
        with self.assertRaisesRegex(ValueError, "退市"):
            self.validate()
        del member["delisted_on"]
        self.histories[A]["data"].pop()
        with self.assertRaisesRegex(ValueError, "日历"):
            self.validate()

    def test_only_confirmed_suspensions_are_carried(self):
        record = self.histories[A]["data"].pop(4)
        day = record["date"]
        self.histories[A]["missing_dates"] = [day]
        with self.assertRaisesRegex(ValueError, "停牌"):
            self.validate()
        self.plan["suspended_dates"] = {A: [day]}
        r = self.validate()
        self.assertEqual(r["selection"]["evidence"][A]["suspended_dates"], [])
        self.assertEqual(r["training"]["inputs"][A]["suspended_dates"], [day])
        security = r["training"]["results"][1]["securities"][A]
        self.assertEqual((security["sessions"], security["tradable_days"]), (6, 5))
        self.assertEqual(security["deferred_sessions"], 1)

    def test_exclude_known_suspension_and_never_relax_filters(self):
        self.histories[A]["data"].pop(3)
        self.histories[A]["missing_dates"] = [AS_OF]
        self.plan["suspended_dates"] = {A: [AS_OF]}
        r = screen(self.plan, self.bundle)
        self.assertEqual(r["selected"], [B])
        self.assertIn({"symbol": A, "reason": "suspended"}, r["excluded"])
        self.plan["filters"]["momentum_pct"]["max"] = -10
        with self.assertRaisesRegex(ValueError, "没有入选"):
            self.validate()

    def use_financials(self):
        self.plan["report_period"] = "2023-12-31"
        self.plan["filters"]["pe"] = {"max": 5}
        self.bundle["financials"] = {
            code: {"kind": "financials", "symbol": code, "market": code[-2:],
                   "source": "synthetic", "currency": "CNY", "timezone": "Asia/Shanghai",
                   "report": "RPT_F10_FINANCE_MAINFINADATA", "period": "2023-12-31",
                   "as_of": AS_OF, "notice_date": "2024-04-20", "update_date": "2024-05-09",
                   "data": {"basic_eps": {"field": "EPSJB", "unit": "CNY/股", "value": 2}}}
            for code in self.histories
        }

    def test_legacy_holdout_and_screen_reject_mixed_sources(self):
        self.use_financials()
        # C is excluded, but its prices and EPS still affect screening.
        for record, source in ((self.histories[C], "tencent"), (self.bundle["financials"][C], "eastmoney")):
            with self.subTest(source=source), patch.dict(record, source=source):
                with self.assertRaisesRegex(ValueError, "合成"):
                    screen(self.plan, self.bundle)
                with self.assertRaisesRegex(ValueError, "合成"):
                    self.validate()
        with patch.dict(self.bundle["benchmark"], source="csindex"):
            with self.assertRaisesRegex(ValueError, "合成"):
                self.validate()

    def test_nonpositive_earnings_exclude_only_that_company_when_pe_is_required(self):
        self.use_financials()
        eps = self.bundle["financials"][A]["data"]["basic_eps"]
        for value in (0, -1):
            eps["value"] = value
            selection = self.validate()["selection"]
            self.assertEqual(selection["selected"], [B])
            self.assertIn({"symbol": A, "reason": "nonpositive_eps", "failed": ["pe"]},
                          selection["excluded"])
        eps["value"] = None
        with self.assertRaisesRegex(ValueError, "不可评估"):
            self.validate()

    def test_financial_identity_update_time_and_revision(self):
        self.use_financials()
        before = self.validate()
        self.assertEqual(before["selection"]["ranking"][0]["factors"]["pe"], 5)
        report = self.bundle["financials"][A]
        report["data"]["basic_eps"]["value"] = 3
        after = self.validate()
        self.assertEqual(before["selection"]["selected"], after["selection"]["selected"])
        self.assertNotEqual(before["training"]["frozen_sha256"], after["training"]["frozen_sha256"])
        for field, bad in (("notice_date", AS_OF), ("update_date", TRAIN), ("symbol", B)):
            with self.subTest(field=field), patch.dict(report, {field: bad}):
                with self.assertRaisesRegex(ValueError, A):
                    self.validate()

    def test_hand_calculation_includes_first_open_and_counts_only_scored_sessions(self):
        r = self.validate()
        self.assertEqual(r["selection"], screen(self.plan, self.bundle))
        train, test = r["training"], r["out_of_sample"]
        one, three = train["results"]
        self.assertEqual(one["portfolio"]["return_pct"], -0.34025)
        self.assertEqual(three["portfolio"]["final_equity"], 20379.72)
        self.assertEqual(three["portfolio"]["max_drawdown_pct"], 0.4452)
        self.assertEqual(three["excess_return_pp"], 0.8986)
        self.assertEqual(three["securities"][A]["tradable_days"], 6)
        self.assertEqual((train["anchor"], train["start"], train["end"]), (AS_OF, "2025-01-10", TRAIN))
        self.assertEqual((test["anchor"], test["start"], test["end"]), (TRAIN, "2025-01-20", END))
        self.assertEqual(len(test["results"]), 1)
        winner = test["results"][0]
        self.assertEqual(winner["strategy"], three["strategy"])
        self.assertEqual(winner["portfolio"]["initial_equity"], 20000)
        self.assertEqual(winner["portfolio"]["final_equity"], 20090.96)
        self.assertEqual(winner["benchmark"]["return_pct"], -1.980198)
        self.assertEqual(winner["excess_return_pp"], 2.434998)
        self.assertEqual(winner["securities"][A]["final_shares"], 400)

    def test_holdout_mutations_do_not_change_training_or_selection(self):
        before = self.validate()
        self.histories[A]["data"][-1]["close"] = 10.51
        self.bundle["benchmark"]["data"][-1]["close"] = 110
        self.strategies.reverse()
        after = self.validate()
        self.assertEqual(before["selection"], after["selection"])
        self.assertEqual(before["training"], after["training"])
        self.assertNotEqual(before["out_of_sample"], after["out_of_sample"])
        self.assertNotEqual(before["run_sha256"], after["run_sha256"])

    def test_warmup_does_not_transfer_positions_or_cash_flows(self):
        self.strategies = [self.strategies[1]]
        self.strategies[0]["exit"]["holding_days"] = 20
        self.histories[A]["data"][10]["cash_dividend"] = 0.2
        r = self.validate(end="2025-01-20")
        self.assertEqual(r["training"]["results"][0]["securities"][A]["final_shares"], 400)
        test = r["out_of_sample"]["results"][0]
        self.assertEqual(test["securities"][A]["total_dividends"], 0)
        self.assertEqual(test["portfolio"]["return_pct"], 0)
        self.assertEqual(test["fills"], 0)
        self.assertTrue(test["warnings"])

    def test_candidate_ties_use_name_and_version_after_precise_score(self):
        low = self.strategies[1]
        self.strategies = [{**low, "version": 2}, {**low, "name": "z"}, low]
        self.assertEqual(self.validate()["training"]["winner"], {"name": "three-down", "version": 1})
        index = [{"date": AS_OF, "close": 100}, {"date": TRAIN, "close": 100}]

        def score(cents):
            return score_performance({"a": [{"date": TRAIN, "equity": Decimal(10**10) + cents}]},
                                     Decimal(10**10), index)
        first, worse = score(Decimal("525.90"))
        second, better = score(Decimal("525.91"))
        self.assertEqual(first["portfolio"]["return_pct"], second["portfolio"]["return_pct"])
        self.assertLess(better, worse)

    def test_candidate_comparability_and_chronology(self):
        for options in ({"train_end": AS_OF}, {"train_end": END}, {"train_end": "2025-01-18"},
                        {"end": "2025-01-25"}, {"benchmark": "600036.SH"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.validate(**options)
        for other in ({"name": "one-down"}, {"initial_cash": 5000},
                      {"costs": {**self.strategies[0]["costs"], "slippage_bps": 0}}):
            with self.subTest(strategy=other), patch.dict(self.strategies[1], other):
                with self.assertRaises(ValueError):
                    self.validate()

    def test_benchmark_identity_coverage_and_normalization(self):
        original = self.validate()
        index = self.bundle["benchmark"]
        index["data"][1]["close"] = Decimal("99.00")
        self.assertEqual(original, self.validate())
        for bad in ({"symbol": "000001.SZ"}, {"currency": "USD"}, {"data": index["data"][1:]},
                    {"data": index["data"][:-1]}, {"data": index["data"][::-1]}):
            with self.subTest(keys=bad.keys()), patch.dict(index, bad), self.assertRaises(ValueError):
                self.validate()

    def test_online_requests_share_calendar_and_observe_phase_boundaries(self):
        expected = self.validate()
        sessions = set(map(date.fromisoformat, self.bundle["sessions"]))
        calls = []

        def history(symbol, start, end, adjustment):
            self.assertEqual(adjustment, "none")
            code = symbol.canonical
            calls.append((code, str(start), str(end)))
            rows = self.histories[code]["data"]
            return {"source": "synthetic", "adjustment": "none", "warnings": [],
                    "data": [r for r in rows if str(start) <= r["date"] <= str(end)]}

        def benchmark(code, start, end, **kwargs):
            self.assertIs(kwargs["sessions"], sessions)
            calls.append((code, start, end))
            return self.bundle["benchmark"]

        with patch("equity_agent_lab.research.inputs.trading_days", return_value=sessions) as calendar, \
                patch.object(market.history, "history", side_effect=history), \
                patch.object(market, "get_benchmark", side_effect=benchmark):
            self.assertEqual(expected, self.validate(data=None))
        calendar.assert_called_once()
        self.assertEqual(calls[:3], [(s, "2025-01-06", AS_OF) for s in (B, A, C)])
        self.assertEqual(calls[3:6], [("000300.SH", AS_OF, TRAIN), (A, "2025-01-10", TRAIN),
                                      (B, "2025-01-10", TRAIN)])
        self.assertEqual(calls[6:], [("000300.SH", TRAIN, END), (A, "2025-01-20", END),
                                     (B, "2025-01-20", END)])

    def test_online_revision_at_shared_index_anchor_is_detected(self):
        days = set(map(date.fromisoformat, self.bundle["sessions"]))
        index = self.bundle["benchmark"]
        revised = deepcopy(index)
        next(r for r in revised["data"] if r["date"] == TRAIN)["close"] = 100

        def history(code, start, end, **kwargs):
            raw = self.histories[code]
            return {**raw, "start": start, "end": end,
                    "data": [r for r in raw["data"] if start <= r["date"] <= end]}
        with patch("equity_agent_lab.research.inputs.trading_days", return_value=days), \
                patch.object(market, "get_history", side_effect=history), \
                patch.object(market, "get_benchmark", side_effect=[index, revised]), \
                self.assertRaisesRegex(ValueError, "分界日"):
            self.validate(data=None)

    def test_source_change_requires_the_same_provider_and_unchanged_prior_data(self):
        days = set(map(date.fromisoformat, self.bundle["sessions"]))
        raw = {**self.histories[A], "start": self.plan["history_start"]}
        first = {**raw, "end": AS_OF, "data": raw["data"][:4]}
        fallback = {**raw, "source": "eastmoney", "start": "2025-01-10", "end": TRAIN,
                    "data": raw["data"][4:10]}
        full = {**raw, "end": TRAIN, "data": raw["data"][:10]}
        changed = deepcopy(full)
        changed["data"][0]["volume_lots"] += 1
        for retry, error in ((changed, "修订"), ({**full, "source": "eastmoney"}, "数据源"),
                             (full, None)):
            with self.subTest(error=error), \
                    patch("equity_agent_lab.research.inputs.trading_days", return_value=days), \
                    patch.object(market, "get_history", side_effect=[first, fallback, retry]):
                inputs = Inputs(self.plan, END, None)
                inputs.security(A, AS_OF)
                if error:
                    with self.assertRaisesRegex(ValueError, error):
                        inputs.security(A, TRAIN)
                else:
                    self.assertEqual(len(inputs.security(A, TRAIN)[1]), 10)
