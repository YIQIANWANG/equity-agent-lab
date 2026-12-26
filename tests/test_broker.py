"""Opening executions with synthetic prices and explicit, illustrative cost rates."""

import unittest
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from equity_agent_lab.backtest.broker import execute


def order(side="buy", *, cash="2010", opening="10", shares=0, pct="100",
          bought_on=None, upper=None, lower=None, star=False, **fees):
    rates = {"commission_bps": "3", "minimum_commission": "5", "transfer_bps": "0.1",
             "sell_tax_bps": "5", "slippage_bps": "0"}
    rates.update(fees)
    costs = SimpleNamespace(**{name: Decimal(value) for name, value in rates.items()})
    strategy = SimpleNamespace(position_pct=Decimal(pct), costs=costs)
    return execute(
        side=side, day=date(2025, 1, 6), bought_on=bought_on, cash=Decimal(cash),
        shares=shares, opening=Decimal(opening), star=star, strategy=strategy,
        upper=Decimal(upper) if upper is not None else None,
        lower=Decimal(lower) if lower is not None else None,
    )


FRIDAY = date(2025, 1, 3)
MONDAY = date(2025, 1, 6)


class BrokerTest(unittest.TestCase):
    def test_round_trip_slippage_only_charged_in_fill_price(self):
        buy = order(slippage_bps="10")
        self.assertEqual((buy.status, buy.reason), ("filled", None))
        self.assertEqual((buy.quantity, buy.shares_after, buy.price), (200, 200, Decimal("10.01")))
        self.assertEqual((buy.commission, buy.transfer_fee, buy.sell_tax), (5, Decimal("0.02"), 0))
        self.assertEqual((buy.slippage, buy.fees, buy.cash_after), (2, Decimal("5.02"), Decimal("2.98")))

        sell = order("sell", cash=buy.cash_after, shares=buy.shares_after,
                     opening="11", bought_on=FRIDAY, slippage_bps="10")
        self.assertEqual((sell.quantity, sell.price, sell.shares_after), (200, Decimal("10.99"), 0))
        self.assertEqual((sell.commission, sell.transfer_fee, sell.sell_tax),
                         (5, Decimal("0.02"), Decimal("1.10")))
        self.assertEqual((sell.slippage, sell.fees, sell.cash_after), (2, Decimal("6.12"), Decimal("2194.86")))

    def test_round_each_charge_to_cent_before_summing(self):
        sell = order("sell", shares=100, opening="10.50", cash="0", bought_on=FRIDAY,
                     commission_bps="1", minimum_commission="0", transfer_bps="1")
        # 0.105, 0.105 and 0.525 become 0.11, 0.11 and 0.53.
        self.assertEqual((sell.commission, sell.transfer_fee, sell.sell_tax),
                         (Decimal("0.11"), Decimal("0.11"), Decimal("0.53")))
        self.assertEqual(sell.cash_after, Decimal("1049.25"))

    def test_budget_includes_charges_without_rounding_up_half_a_cent(self):
        for cash, quantity in [("4010.03", 100), ("4010.04", 200)]:
            with self.subTest(cash=cash):
                buy = order(cash=cash, pct="50")
                self.assertEqual(buy.quantity, quantity)
                self.assertLessEqual(Decimal(cash) - buy.cash_after, Decimal(cash) / 2)

    def test_star_minimum_then_single_share_increment(self):
        self.assertEqual(order(star=True, cash="2005.01").reason, "insufficient_cash")
        for cash, quantity in [("2005.02", 200), ("2015.02", 201)]:
            buy = order(star=True, cash=cash)
            self.assertEqual((buy.quantity, buy.cash_after), (quantity, 0))
        self.assertEqual(order(cash="2015.02").quantity, 200)
        self.assertEqual(order("sell", shares=201, bought_on=FRIDAY, star=True).quantity, 201)

    def test_round_final_price_and_cap_adverse_slippage(self):
        self.assertEqual(order(slippage_bps="5").price, Decimal("10.01"))
        self.assertEqual(order("sell", shares=100, bought_on=FRIDAY, slippage_bps="5").price, 10)
        buy = order(lower="10", upper="10.02", slippage_bps="50")
        sell = order("sell", shares=100, bought_on=FRIDAY, upper="10", lower="9.98", slippage_bps="50")
        self.assertEqual((buy.price, buy.slippage), (Decimal("10.02"), 4))
        self.assertEqual((sell.price, sell.slippage), (Decimal("9.98"), 2))

    def test_rejection_has_no_money_or_share_movement(self):
        for reason, kwargs in [
            ("limit_up", {"upper": "10"}),
            ("limit_down", {"side": "sell", "lower": "10", "bought_on": FRIDAY, "shares": 100}),
            ("t_plus_one", {"side": "sell", "bought_on": MONDAY, "shares": 100}),
            ("t_plus_one", {"side": "sell", "shares": 100}),
            ("no_position", {"side": "sell"}),
            ("already_in_position", {"shares": 100, "bought_on": FRIDAY}),
            ("insufficient_cash", {"cash": "1005.00"}),
            ("insufficient_cash", {"side": "sell", "shares": 100, "opening": "0.01", "cash": "0", "bought_on": FRIDAY}),
        ]:
            with self.subTest(reason=reason):
                fill = order(**kwargs)
                self.assertEqual((fill.status, fill.reason), ("rejected", reason))
                self.assertEqual((fill.price, fill.quantity, fill.fees, fill.slippage), (None, 0, 0, 0))
                self.assertEqual(fill.shares_after, kwargs.get("shares", 0))
                self.assertEqual(fill.cash_after, Decimal(kwargs.get("cash", "2010")))

    def test_invalid_account_or_prices(self):
        for kwargs in ({"side": "short"}, {"shares": -1}, {"cash": "-1"}, {"opening": "NaN"},
                       {"opening": "0"}, {"upper": "9", "lower": "11"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                order(**kwargs)
