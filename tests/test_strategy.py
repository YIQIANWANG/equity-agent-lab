import json
import unittest
from dataclasses import FrozenInstanceError
from decimal import Decimal

from equity_agent_lab.backtest.strategy import parse_strategy


def config(**changes):
    return {
        "schema_version": 1, "name": "three-down", "version": 1,
        "initial_cash": 100000, "position_pct": 50,
        "costs": {"commission_bps": 3, "minimum_commission": 5, "sell_tax_bps": 5,
                  "transfer_bps": 0.1, "slippage_bps": 5},
        "entry": {"consecutive_down": 3}, "exit": {"holding_days": 5},
        **changes,
    }


def prices(*values):
    return [Decimal(v) for v in values]


class StrategyTest(unittest.TestCase):
    def test_canonical_json_is_exact_and_detached(self):
        obj = config(name="均线-1", initial_cash=Decimal("999999999999.99"),
                     position_pct=Decimal("0.000001"),
                     entry={"rsi_below": {"period": 4, "threshold": Decimal("22.123456")}},
                     exit={"sma_cross_below": {"fast": 2, "slow": 4}})
        strategy = parse_strategy(obj)
        self.assertEqual(strategy.costs.transfer_bps, Decimal("0.1"))
        saved = strategy.to_dict()
        encoded = json.dumps(saved, allow_nan=False)
        self.assertEqual(parse_strategy(json.loads(encoded)), strategy)
        decoded = json.loads(encoded, parse_float=Decimal, parse_int=Decimal)
        self.assertEqual(parse_strategy(decoded), strategy)
        obj["entry"]["rsi_below"]["period"] = 8
        saved["costs"]["transfer_bps"] = 9
        self.assertEqual(json.dumps(strategy.to_dict()), encoded)
        with self.assertRaises(FrozenInstanceError):
            strategy.costs.sell_tax_bps = Decimal(0)
        self.assertEqual(parse_strategy(config()).to_dict(), config())

    def test_consecutive_down_and_holding_count(self):
        strategy = parse_strategy(config())
        self.assertFalse(strategy.entry_signal(prices(5, 4, 3)))
        self.assertFalse(strategy.entry_signal(prices(5, 4, 4, 3)))
        self.assertTrue(strategy.entry_signal(prices(2, 5, 4, 3, 2)))
        closes = prices(5, 4, 3, 2, 1, 1)
        self.assertFalse(strategy.exit_signal(closes, 4))
        self.assertTrue(strategy.exit_signal(closes, 5))
        self.assertTrue(strategy.exit_signal(closes, 6))

    def test_simple_rsi_uses_last_n_changes_and_strict_threshold(self):
        def signal(threshold, *values):
            rule = {"period": 3, "threshold": threshold}
            return parse_strategy(config(entry={"rsi_below": rule})).entry_signal(prices(*values))

        self.assertFalse(signal(100, 3, 2, 1))  # insufficient
        self.assertFalse(signal(100, 1, 2, 3, 4))
        self.assertTrue(signal(1, 4, 3, 2, 1))
        self.assertFalse(signal(0, 4, 3, 2, 1))
        self.assertFalse(signal(50, 3, 3, 3, 3))
        self.assertTrue(signal(51, 3, 3, 3, 3))
        self.assertFalse(signal(50, 100, 10, 12, 11, 10))
        self.assertTrue(signal(50.000001, 1, 10, 12, 11, 10))

    def test_sma_cross_needs_two_windows_and_strict_current_side(self):
        rule = {"fast": 2, "slow": 3}
        strategy = parse_strategy(config(entry={"sma_cross_above": rule},
                                         exit={"sma_cross_below": rule}))
        self.assertFalse(strategy.entry_signal(prices(1, 1, 3)))
        self.assertFalse(strategy.entry_signal(prices(1, 2, 3, 4)))
        self.assertFalse(strategy.entry_signal(prices(4, 1, 1, 1)))
        self.assertTrue(strategy.entry_signal(prices(1, 1, 1, 3)))
        self.assertFalse(strategy.exit_signal(prices(1, 3, 3, 3), 1))
        self.assertTrue(strategy.exit_signal(prices(3, 3, 3, 1), 1))

    def test_all_entry_conditions_and_any_exit(self):
        cross = {"fast": 2, "slow": 3}
        entry = {"consecutive_down": 1, "rsi_below": {"period": 2, "threshold": 70},
                 "sma_cross_above": cross}
        strategy = parse_strategy(config(entry=entry, exit={"sma_cross_below": cross,
                                                            "holding_days": 2}))
        self.assertTrue(strategy.entry_signal(prices(6, 3, 5, 4)))
        self.assertFalse(strategy.entry_signal(prices(6, 3, 6, 5)))  # RSI 75
        self.assertFalse(strategy.entry_signal(prices(6, 5, 4, 3)))  # no cross
        self.assertFalse(strategy.entry_signal(prices(6, 5, 1, 10)))  # no decline
        self.assertFalse(strategy.exit_signal(prices(5), 1))
        self.assertTrue(strategy.exit_signal(prices(5, 5), 2))
        self.assertTrue(strategy.exit_signal(prices(3, 3, 3, 1), 1))

    def test_closed_schema(self):
        obj = config()
        for key in obj:
            with self.subTest(missing=key), self.assertRaises(ValueError):
                parse_strategy({k: v for k, v in obj.items() if k != key})
        for bad in [None, [], config(extra=1), config(entry={}), config(exit=None),
                    config(entry={"expr": "1+2"}), config(exit={"consecutive_down": 2}),
                    config(entry={"rsi_below": {"period": 2}}),
                    config(exit={"sma_cross_below": {"fast": 1, "slow": 2, "extra": 0}}),
                    config(costs={}), config(costs=dict(obj["costs"], extra=1))]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_strategy(bad)

    def test_reject_wrong_types_and_out_of_range_values(self):
        for key, values in [
            ("name", ["", "x" * 65, "../bad", 1]),
            ("version", [True, "1", 0, -1, 1.5, Decimal("Infinity")]),
            ("schema_version", [True, 2]),
            ("initial_cash", [0, 10**12 + 1, 1.001, Decimal("100000.0000000000000000000000001")]),
            ("position_pct", [0, -1, "1", 101, float("nan"), 1.0000001]),
            ("entry", [{"consecutive_down": v} for v in [0, False, None, "1", -1]]),
            ("entry", [{"rsi_below": {"period": 1, "threshold": v}} for v in [-1, 101, 0.0000001]]),
            ("exit", [{"holding_days": False}, {"sma_cross_below": {"fast": 2, "slow": 2}}]),
        ]:
            for value in values:
                with self.subTest(field=key, value=value), self.assertRaises(ValueError):
                    parse_strategy(config(**{key: value}))

    def test_costs_are_finite_and_bounded(self):
        fees = config()["costs"]
        for field in fees:
            for value in [True, -1, 0.0000001, float("inf"), Decimal("NaN"), "0"]:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    parse_strategy(config(costs={**fees, field: value}))
        for invalid in [dict(slippage_bps=10000), dict(commission_bps=9995),
                        dict(minimum_commission=0.001), dict(minimum_commission=10**12 + 1)]:
            with self.assertRaises(ValueError):
                parse_strategy(config(costs={**fees, **invalid}))
