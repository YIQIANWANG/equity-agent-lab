import json
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

from equity_agent_lab.backtest import parse_strategy, run_backtest
from equity_agent_lab.backtest.data import price_limits
from equity_agent_lab.market.common import parse_symbol
from equity_agent_lab.market.history import _bars


ROOT = Path(__file__).resolve().parents[1]


class BacktestTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads((ROOT / "strategies/three-down.json").read_text())
        self.history = json.loads((ROOT / "tests/fixtures/backtest.json").read_text())
        self.rows = self.history["data"]

    def simulate(self):
        return run_backtest(self.config, self.history)

    def test_hand_checked_cash_and_fills(self):
        result = self.simulate()
        buy, sell = result["orders"]
        self.assertEqual((buy["signal_date"], buy["date"]), ("2025-01-09", "2025-01-10"))
        self.assertEqual((sell["signal_date"], sell["date"]), ("2025-01-16", "2025-01-17"))
        self.assertEqual((buy["price"], buy["quantity"], buy["fees"]), (10.01, 400, 5.04))
        self.assertEqual((buy["cash_after"], buy["shares_after"]), (5990.96, 400))
        self.assertEqual((sell["price"], sell["fees"], sell["sell_tax"]), (10.99, 7.24, 2.20))
        self.assertEqual((sell["cash_after"], sell["shares_after"]), (10379.72, 0))
        metrics = result["metrics"]
        self.assertEqual(metrics["total_fees"], 12.28)
        self.assertEqual(metrics["total_slippage"], 8)
        self.assertEqual(metrics["return_pct"], 3.7972)
        self.assertEqual(metrics["max_drawdown_pct"], 0.8904)
        self.assertEqual(metrics["final_equity"], 10379.72)
        self.assertEqual(metrics["round_trips"], 1)
        self.assertEqual(metrics["net_profit"], 379.72)

    def test_future_changes_do_not_affect_signals_or_opening_fills(self):
        baseline = self.simulate()
        self.rows[4].update(high=10.70, low=10, close=10.70)
        self.rows[-1].update(open=10.90, close=11.15)
        modified = self.simulate()
        self.assertEqual(baseline["equity_curve"][:4], modified["equity_curve"][:4])
        self.assertEqual(baseline["orders"][0], modified["orders"][0])
        self.assertNotEqual(baseline["input_sha256"], modified["input_sha256"])

    def test_end_does_not_force_liquidation(self):
        self.rows.pop()
        result = self.simulate()
        self.assertEqual(result["pending"], {"side": "sell", "signal_date": "2025-01-16"})
        self.assertEqual(result["metrics"]["final_cash"], 5990.96)
        self.assertEqual(result["metrics"]["final_equity"], 10230.96)
        self.assertEqual(result["metrics"]["final_shares"], 400)
        self.assertEqual(result["metrics"]["round_trips"], 0)
        self.assertEqual(len(result["orders"]), 1)

    def test_stop_on_unconfirmed_gap_then_defer_on_confirmed_suspension(self):
        day = self.rows.pop(4)["date"]
        self.history["missing_dates"] = [day]
        with self.assertRaisesRegex(ValueError, "缺"):
            self.simulate()
        result = run_backtest(self.config, self.history, suspended_dates=[day])
        deferred, buy = result["orders"]
        self.assertEqual((deferred["reason"], deferred["date"]), ("suspended", day))
        self.assertEqual((buy["date"], buy["signal_date"]), ("2025-01-13", "2025-01-09"))

    def test_no_trade_at_limit_up(self):
        self.rows[4].update(open=11, high=11)
        order = self.simulate()["orders"][0]
        self.assertEqual(order["reason"], "limit_up")
        self.assertEqual(order["quantity"], 0)
        self.assertEqual(order["cash_after"], 10000)

    def test_limits_round_each_side_and_follow_board_and_day(self):
        main = parse_symbol("600001")
        self.assertEqual(price_limits(main, date(2025, 1, 7), Decimal("10.05")),
                         (Decimal("11.06"), Decimal("9.05")))
        growth = parse_symbol("300001")
        self.assertEqual(price_limits(growth, date(2020, 8, 21), Decimal("10")), (11, 9))
        self.assertEqual(price_limits(growth, date(2020, 8, 24), Decimal("10")), (12, 8))
        self.assertEqual(price_limits(parse_symbol("688001"), date(2025, 1, 7), Decimal("10")), (12, 8))
        self.rows[4].update(open=10.50, high=10.50, limit_up=10.50, limit_down=9.50)
        self.assertEqual(self.simulate()["orders"][0]["reason"], "limit_up")

    def test_dividend_before_sale_and_no_entitlement_on_buy_day(self):
        self.rows[4]["cash_dividend"] = 0.01
        self.rows[-1]["cash_dividend"] = 0.10
        result = self.simulate()
        self.assertEqual(result["metrics"]["total_dividends"], 40)
        self.assertEqual(result["metrics"]["final_equity"], 10419.72)
        self.assertEqual(result["orders"][1]["net_profit"], 419.72)
        self.rows[3]["cash_dividend"] = 0.20  # Equal total value, not a third decline.
        self.assertEqual(self.simulate()["metrics"]["fills"], 0)

    def test_action_metadata_and_unknown_event(self):
        day = date(2025, 1, 9)
        def normalize(action):
            row = [str(day), 10, 10, 10, 10, 100, action]
            return _bars([row], day, day)[0]

        self.assertEqual(normalize({"FHcontent": "10派1.2元", "cqr": str(day)})["cash_dividend"], 0.12)
        for action in ({"FHcontent": "10送3股"}, {"cqr": str(day)}, {"FHcontent": "10派1元"}):
            self.rows[3] = normalize(action)
            with self.assertRaisesRegex(ValueError, "除权息"):
                self.simulate()

    def test_validation_cannot_be_bypassed_by_explicit_limits_or_objects(self):
        strategy = parse_strategy(self.config)
        broken = replace(strategy, costs=replace(strategy.costs, sell_tax_bps=Decimal("-10")))
        with self.assertRaises(ValueError):
            run_backtest(broken, self.history)
        self.rows[5].update(cash_dividend=99, limit_up=11, limit_down=9)
        with self.assertRaisesRegex(ValueError, "除息"):
            self.simulate()

    def test_normalized_run_identity_and_causality(self):
        result = self.simulate()
        self.history["fetched_at"] = "2026-10-10T08:00:00+08:00"
        self.assertEqual(result, self.simulate())
        self.config["version"] = 2
        self.assertNotEqual(result["run_sha256"], self.simulate()["run_sha256"])
        for n in range(2, len(self.rows)):
            partial = run_backtest(self.config, dict(self.history, data=self.rows[:n]))
            self.assertEqual(partial["equity_curve"], result["equity_curve"][:n])
            self.assertEqual(partial["orders"], [o for o in result["orders"] if o["date"] <= self.rows[n-1]["date"]])

    def test_reject_bad_basis_order_and_range(self):
        for changes in ({"adjustment": "forward"}, {"currency": "HKD"}, {"market": "SZ"},
                        {"data": self.rows[::-1]}, {"data": self.rows * 2}, {"data": []}):
            with self.assertRaises(ValueError):
                run_backtest(self.config, dict(self.history, **changes))
        self.history.update(start="2025-01-01", end="2025-01-17", missing_dates=["2025-02-10"])
        with self.assertRaisesRegex(ValueError, "区间"):
            run_backtest(self.config, self.history, suspended_dates=["2025-02-10"])

    def test_zero_volume_freezes_holding_and_postpones_sell(self):
        self.rows[-1].update(volume_lots=0, open=10.60, close=10.60, high=10.60, low=10.60)
        result = self.simulate()
        self.assertEqual(result["orders"][-1]["reason"], "no_volume")
        self.assertEqual(result["equity_curve"][-1]["held_days"], 5)
        self.assertEqual(result["metrics"]["final_shares"], 400)
        self.assertEqual(result["pending"]["side"], "sell")

    def test_zero_fills_and_no_closed_trades(self):
        self.config["initial_cash"] = 1
        result = self.simulate()
        self.assertEqual(result["metrics"]["fills"], 0)
        self.assertEqual(result["metrics"]["net_profit"], 0)
        self.assertIsNone(result["metrics"]["win_rate_pct"])
        self.assertEqual(result["orders"][0]["reason"], "insufficient_cash")
        self.assertEqual(result["metrics"]["rejection_reasons"],
                         {"insufficient_cash": result["metrics"]["rejections"]})
