"""Declarative component rules, close-to-open ordering and holdout isolation."""
import json
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from equity_agent_lab.backtest import parse_strategy, run_backtest
from equity_agent_lab.providers import read_json
from equity_agent_lab.research import validate

ROOT = Path(__file__).resolve().parents[1]
INDEX = {"index": "000300.SH", "above_sma": 2}


def pool(*symbols, known_on="2025-01-06"):
    return {"source": "demo-v1", "known_on": known_on, "symbols": list(symbols)}


def components(**fields):
    base = read_json(ROOT / "examples/strategies/three-down.json", float)
    return {**base, "schema_version": 2, "market": {}, "universe": {}, "factors": {}, "risk": {},
            "execution": {"timing": "next_open", "on_blocked": "defer"}, **fields}


class ComponentRules(unittest.TestCase):
    def setUp(self):
        self.history = read_json(ROOT / "tests/fixtures/backtest.json")
        self.rows = self.history["data"]

    def test_canonical_components_are_detached_and_round_trip(self):
        config = components(market=dict(INDEX), universe=pool("sh600001", "000001"),
                            factors={"lookback": 2, "max_pct": Decimal("-1.25")},
                            risk={"max_position_pct": 50, "take_profit_pct": 3})
        parsed = parse_strategy(config)
        saved = parsed.to_dict()
        self.assertEqual(saved["universe"]["symbols"], ["000001.SZ", "600001.SH"])
        encoded = json.dumps(saved, allow_nan=False)
        self.assertEqual(parse_strategy(json.loads(encoded, parse_float=Decimal)), parsed)
        config["market"]["above_sma"] = 12
        config["universe"]["symbols"].clear()
        saved["risk"]["take_profit_pct"] = 99
        self.assertEqual(json.dumps(parsed.to_dict()), encoded)

    def test_explicit_sections_and_invalid_component_parameters(self):
        for key in ("market", "universe", "factors", "risk", "execution"):
            config = components()
            del config[key]
            for invalid in (config, {**config, key: None}, {**config, key: {"expr": "x"}}):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    parse_strategy(invalid)
        for key, cases in {
            "market": [dict(INDEX, above_sma=1), dict(INDEX, index="600001.SH"), {"above_sma": 3}],
            "universe": [pool(), pool("600001", "sh600001"), pool("600001.SZ"),
                         pool("600001", known_on="2025-02-29"), dict(pool("600001"), source="../demo")],
            "factors": [{"lookback": True, "min_pct": -1}, {"lookback": 2},
                        {"lookback": 3, "min_pct": -2, "max_pct": -3}, {"lookback": 2, "max_pct": float("inf")}],
            "risk": [{"stop_loss_pct": 0}, {"stop_loss_pct": 101}, {"take_profit_pct": 10001},
                     {"take_profit_pct": True}, {"max_position_pct": 49}],
            "execution": [{}, {"timing": "close", "on_blocked": "defer"},
                          {"timing": "next_open", "on_blocked": "fill"}],
        }.items():
            for value in cases:
                with self.subTest(field=key, value=value), self.assertRaises(ValueError):
                    parse_strategy(components(**{key: value}))

    def test_conflicts_reject_impossible_entries_without_reinterpreting_v1(self):
        legacy = read_json(ROOT / "examples/strategies/three-down.json")
        zero_rsi = {"rsi_below": {"period": 2, "threshold": 0}}
        self.assertFalse(parse_strategy(dict(legacy, entry=zero_rsi)).entry_signal([3, 2, 1]))
        with self.assertRaises(ValueError):
            parse_strategy(components(entry=zero_rsi))
        for days in (1, 3):
            with self.assertRaises(ValueError):
                parse_strategy(components(factors={"lookback": days, "min_pct": 0}))
        parse_strategy(components(factors={"lookback": 4, "min_pct": 0}))

    def test_conflicts_have_strict_boundaries_for_crossovers_rsi_and_positive_prices(self):
        cross = {"consecutive_down": 3, "sma_cross_above": {"fast": 2, "slow": 4}}
        # A strictly descending four-price window cannot have the fast SMA above the slow SMA.
        with self.assertRaises(ValueError):
            parse_strategy(components(entry=cross))
        parse_strategy(components(entry=dict(cross, consecutive_down=2)))
        with self.assertRaises(ValueError):
            parse_strategy(components(factors={"lookback": 3, "max_pct": -100}))
        parse_strategy(components(factors={"lookback": 3, "max_pct": -99.999999}))
        rsi = {"period": 3, "threshold": 50}
        spec = components(entry={"rsi_below": rsi}, factors={"lookback": 3, "min_pct": 0})
        with self.assertRaises(ValueError):
            parse_strategy(spec)
        parse_strategy(dict(spec, factors={"lookback": 2, "min_pct": 0}))
        parse_strategy(dict(spec, entry={"rsi_below": dict(rsi, threshold=50.000001)}))

    def test_neutral_upgrade_preserves_v1_account_and_full_legacy_identity(self):
        original = run_backtest(read_json(ROOT / "examples/strategies/three-down.json"), self.history)
        self.assertEqual(original["run_sha256"], "1935873756f5852da706d6f25af9b11d706ffdc3d414616fb9be0facf070e7f2")
        upgraded = run_backtest(parse_strategy(components()), self.history)
        for field in ("input_sha256", "equity_curve", "pending"):
            self.assertEqual(upgraded[field], original[field])
        self.assertEqual(upgraded["metrics"], dict(original["metrics"], cancellations=0))
        self.assertNotEqual(upgraded["run_sha256"], original["run_sha256"])
        self.assertEqual([o["trigger"] for o in upgraded["orders"]], ["entry", "exit"])
        self.assertTrue(all("trigger" not in o for o in original["orders"]))

    def test_first_session_requires_a_known_eligible_symbol(self):
        for universe in (pool("600001", known_on="2025-01-07"), pool("600036")):
            with self.assertRaises(ValueError):
                run_backtest(components(universe=universe), self.history)
        result = run_backtest(components(universe=pool("600001")), self.history)
        self.assertEqual(result["metrics"]["fills"], 2)

    def test_market_must_match_every_session_and_use_only_the_signal_close(self):
        spec = components(market=INDEX)
        rows = [{"date": bar["date"], "close": 100} for bar in self.rows]
        index = {"kind": "benchmark", "symbol": "000300.SH", "currency": "CNY",
                 "timezone": "Asia/Shanghai", "source": "synthetic", "data": rows}
        for bad in (None, dict(index, symbol="000905.SH"), dict(index, currency="USD"), dict(index, source="csindex"),
                    dict(index, data=rows[1:]), dict(index, data=rows[::-1]),
                    dict(index, data=rows[:-1] + [dict(rows[-1], close=False)])):
            with self.subTest(index=bad), self.assertRaises(ValueError):
                run_backtest(spec, self.history, benchmark=bad)
        with self.assertRaises(ValueError):
            run_backtest(spec, dict(self.history, benchmark=index), benchmark=index)
        flat = run_backtest(spec, self.history, benchmark=index)
        self.assertEqual(flat["orders"], [])
        rows[3]["close"] = 101  # Above SMA on signal day only.
        result = run_backtest(spec, dict(self.history, benchmark=index))
        self.assertEqual([o["date"] for o in result["orders"]], ["2025-01-10", "2025-01-17"])
        rows[-1]["close"] = 105
        later = run_backtest(spec, self.history, benchmark=index)
        self.assertEqual(result["orders"], later["orders"])
        self.assertNotEqual(result["input_sha256"], later["input_sha256"])
        self.assertNotEqual(result["run_sha256"], later["run_sha256"])

    def test_momentum_counts_only_in_window_dividends_and_valid_sessions(self):
        # 10 -> (9.70 + 0.10), a loss of exactly 2%. The initial dividend belongs to the past.
        self.rows[0].update(open=10, low=10, close=10, cash_dividend=0.50)
        self.rows[1].update(open=10, low=10, high=10, close=10, volume_lots=0)
        self.rows[2].update(open=9.80, low=9.70, close=9.70, cash_dividend=0.10)
        history = dict(self.history, data=self.rows[:3])
        for window, minimum, buys in [(1, -2, True), (1, -1.99, False), (2, -2, False)]:
            filters = {"lookback": window, "min_pct": minimum, "max_pct": -1.99}
            spec = components(entry={"consecutive_down": 1}, factors=filters)
            result = run_backtest(spec, history)
            self.assertEqual(bool(result["pending"]), buys)

    def test_stop_loss_uses_fill_price_ignores_buy_day_dividend_and_preempts_exit(self):
        # Fill 10.01 -> close 9.80 loses 2.098%, versus 2% using the unadjusted open.
        self.rows[4]["cash_dividend"] = Decimal("0.10")
        spec = components(risk={"stop_loss_pct": 2.05}, exit={"holding_days": 1})
        buy, sell = run_backtest(spec, self.history)["orders"]
        self.assertEqual((buy["price"], buy["date"]), (10.01, "2025-01-10"))
        self.assertEqual((sell["trigger"], sell["signal_date"], sell["date"]),
                         ("stop_loss", buy["date"], "2025-01-13"))

    def test_take_profit_is_inclusive_of_earned_cash_but_excludes_fees(self):
        spec = components(risk={"take_profit_pct": 1})
        spec["costs"]["slippage_bps"] = 0
        self.rows[5]["cash_dividend"] = Decimal("0.10")
        result = run_backtest(spec, self.history)
        buy, sell = result["orders"]
        self.assertEqual((buy["price"], sell["trigger"], sell["signal_date"], sell["date"]),
                         (10, "take_profit", "2025-01-13", "2025-01-14"))
        self.assertEqual(result["metrics"]["total_dividends"], 40)

    def test_cancellation_applies_to_blocked_buys_and_sells_but_not_price_limits(self):
        spec = components(execution={"timing": "next_open", "on_blocked": "cancel"})
        gap = self.rows[4]["date"]
        missing = dict(self.history, data=self.rows[:4] + self.rows[5:], missing_dates=[gap])
        dropped = run_backtest(spec, missing, suspended_dates=[gap])
        order, = dropped["orders"]
        self.assertEqual((order["status"], order["reason"]), ("cancelled", "suspended"))
        self.assertEqual(dropped["metrics"]["fills"], 0)
        self.assertEqual(dropped["metrics"]["cancellations"], 1)
        self.assertEqual(dropped["metrics"]["rejections"], 0)
        self.assertEqual(dropped["metrics"]["deferred_sessions"], 0)
        delayed = run_backtest(components(), missing, suspended_dates=[gap])
        self.assertEqual([o["status"] for o in delayed["orders"]], ["deferred", "filled"])
        self.rows[-1].update(open=10.60, close=10.60, high=10.60, low=10.60, volume_lots=0)
        result = run_backtest(spec, self.history)
        self.assertEqual(result["orders"][-1]["status"], "cancelled")
        self.assertEqual(result["metrics"]["final_shares"], 400)
        self.assertIsNone(result["pending"])
        self.rows[4].update(open=11, high=11)
        rejected = run_backtest(spec, self.history)["orders"][0]
        self.assertEqual((rejected["status"], rejected["reason"]), ("rejected", "limit_up"))


class ComponentHoldout(unittest.TestCase):
    def setUp(self):
        self.plan = read_json(ROOT / "examples/screen.json")
        self.data = read_json(ROOT / "tests/fixtures/research.json")
        self.members = [m["symbol"] for m in self.plan["universe"]["members"]]

    def evaluate(self, *strategies, **options):
        return validate(self.plan, list(strategies), train_end="2025-01-17", end="2025-01-24",
                        data=self.data, **options)

    def test_pool_conflicts_cover_even_excluded_members_before_any_fetch(self):
        # The last name fails M3 ranking, but still belongs to the declared universe.
        cases = [components(universe=pool(*self.members[:-1])),
                 components(universe=pool(*self.members, known_on="2025-01-10")),
                 components(market=dict(INDEX, index="000905.SH"))]
        with patch("equity_agent_lab.research.inputs.trading_days", side_effect=AssertionError("late check")):
            for spec in cases:
                with self.subTest(spec=spec), self.assertRaises(ValueError):
                    validate(self.plan, [spec], train_end="2025-01-17", end="2025-01-24")

    def test_mixed_candidates_keep_their_own_filters_on_the_warmup_close(self):
        legacy = read_json(ROOT / "examples/strategies/three-down.json")
        filtered = components(version=2, factors={"lookback": 1, "max_pct": -10},
                              universe=pool(*self.members, known_on=self.plan["as_of"]))
        result = self.evaluate(filtered, legacy)
        self.assertEqual([r["fills"] for r in result["training"]["results"]], [2, 0])
        self.assertEqual(result["training"]["winner"], {"name": "three-down", "version": 1})
        self.assertEqual(result, self.evaluate(legacy, filtered))

    def test_reject_mixed_sources_even_for_excluded_stocks_and_unfiltered_index(self):
        excluded = self.data["histories"]["600519.SH"]
        spec = components(market=INDEX)
        with patch.dict(excluded, source="tencent"), self.assertRaisesRegex(ValueError, "合成"):
            self.evaluate(spec)
        with patch.dict(self.data["benchmark"], source="csindex"), self.assertRaisesRegex(ValueError, "合成"):
            self.evaluate(components())

    def test_market_window_continues_across_split_without_seeing_future_closes(self):
        spec = components(market=INDEX, entry={"consecutive_down": 1})
        # Training ends on a decline in the stock and a rise in the index.
        self.data["histories"]["600036.SH"]["data"][9].update(close=10.50, low=10.50)
        levels = self.data["benchmark"]["data"]
        levels[6]["close"] = 103
        traces = []
        result = self.evaluate(spec, traces=traces)
        self.assertEqual(traces[0]["orders"], [])  # No market history at the selection close.
        first = traces[1]["orders"][0]
        self.assertEqual((first["signal_date"], first["date"]), ("2025-01-17", "2025-01-20"))
        for row in levels[7:]:
            row["close"] += 20
        changed = self.evaluate(spec)
        self.assertEqual(result["training"], changed["training"])
        self.assertNotEqual(result["run_sha256"], changed["run_sha256"])
