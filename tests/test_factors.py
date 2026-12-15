"""Hand-calculated synthetic equity paths and point-in-time report checks."""

import unittest
from datetime import date, timedelta
from decimal import Decimal, localcontext

from equity_agent_lab.backtest.data import Bar
from equity_agent_lab.research.factors import FINANCIAL_FACTORS, calculate_factors


DAY = date(2025, 6, 12)
WINDOW = {"momentum_pct", "max_drawdown_pct", "volatility_pct"}


def bar(offset, price=100, cash=0, blocked=None):
    return Bar(DAY + timedelta(days=offset), close=Decimal(price) if not blocked else None,
               dividend=Decimal(cash), blocked=blocked)


def report(**changes):
    return {
        "kind": "financials", "currency": "CNY", "timezone": "Asia/Shanghai",
        "source": "synthetic", "report": "RPT_F10_FINANCE_MAINFINADATA",
        "period": "2024-12-31", "as_of": DAY.isoformat(),
        "notice_date": "2025-03-31", "update_date": "2025-06-11",
        "data": {
            "basic_eps": {"field": "EPSJB", "unit": "CNY/股", "value": 2.5},
            "weighted_roe_pct": {"field": "ROEJQ", "unit": "%", "value": 12.3},
            "revenue": {"field": "TOTALOPERATEREVE", "unit": "CNY", "value": 1000},
            "net_profit_parent": {"field": "PARENTNETPROFIT", "unit": "CNY", "value": -5},
        },
        **changes,
    }


class PriceFactorsTest(unittest.TestCase):
    def test_cash_is_not_reinvested_or_collected_on_initial_close(self):
        # One share plus cash marks 100, 105, 99.75. Simple returns are +5% and -5%.
        bars = [bar(-3), bar(-2, cash=1), bar(-1, 104, 1), bar(0, "98.75")]
        factors = calculate_factors(bars, 2, WINDOW)
        self.assertEqual(factors["momentum_pct"], Decimal("-0.25"))
        self.assertEqual(factors["max_drawdown_pct"], 5)
        self.assertAlmostEqual(factors["volatility_pct"] ** 2, Decimal(12600))
        self.assertTrue(all(isinstance(v, Decimal) for v in factors.values()))
        with localcontext() as ctx:
            ctx.prec = 6
            self.assertEqual(calculate_factors(bars, 2, WINDOW), factors)

    def test_blocked_sessions_keep_previous_mark_and_count_toward_window(self):
        bars = [bar(-6), bar(-3, blocked="suspended"), bar(-2, 110),
                bar(-1, blocked="no_volume"), bar(0, 99)]
        factors = calculate_factors(bars, 3, WINDOW)
        self.assertEqual(factors["momentum_pct"], -1)
        self.assertEqual(factors["max_drawdown_pct"], 10)
        self.assertAlmostEqual(factors["volatility_pct"] ** 2, Decimal(25200))
        with self.assertRaisesRegex(ValueError, "起点"):
            calculate_factors(bars[1:], 3, WINDOW)
        for blocked in ("suspended", "no_volume"):
            with self.assertRaisesRegex(ValueError, "选股日"):
                calculate_factors([bar(-2), bar(-1), bar(0, blocked=blocked)], 2, WINDOW)

    def test_trailing_365_days_include_today_and_require_full_history(self):
        bars = [bar(-365, cash=10), bar(-364, cash=1), bar(-10, cash=2), bar(0, 50, "0.5")]
        names = {"dividend_yield_pct"}
        for start in (0, 1):
            self.assertEqual(calculate_factors(bars[start:], 2, names), {"dividend_yield_pct": 7})
        with self.assertRaisesRegex(ValueError, "365"):
            calculate_factors(bars[2:], 2, names)

    def test_reject_invalid_window_or_marks(self):
        for bars in ([], [bar(-1), bar(0)], [bar(-2), bar(-1), bar(-1)],
                     [bar(-2), bar(-1), Bar(DAY)], [bar(-2), bar(-1), bar(0, "NaN")]):
            with self.assertRaises(ValueError):
                calculate_factors(bars, 2, WINDOW)
        for n, names in [(True, WINDOW), (1, WINDOW), (2, set()), (2, {"unknown"})]:
            with self.assertRaises(ValueError):
                calculate_factors([bar(-2), bar(-1), bar(0)], n, names)


class FinancialFactorsTest(unittest.TestCase):
    def test_only_requested_values_and_no_premature_rounding(self):
        full = calculate_factors([bar(0)], 20, FINANCIAL_FACTORS, report())
        self.assertEqual(full, {"basic_eps": Decimal("2.5"), "weighted_roe_pct": Decimal("12.3"),
                                "revenue": 1000, "net_profit_parent": -5, "pe": 40})
        earlier = report(source="eastmoney", as_of="2025-06-11")
        self.assertEqual(calculate_factors([bar(0)], 20, {"pe"}, earlier), {"pe": 40})

    def test_pe_requires_positive_annual_basic_eps(self):
        for eps in (0, -1):
            obj = report()
            obj["data"]["basic_eps"]["value"] = eps
            self.assertEqual(calculate_factors([bar(0)], 2, {"basic_eps"}, obj), {"basic_eps": eps})
            with self.assertRaisesRegex(ValueError, "为正"):
                calculate_factors([bar(0)], 2, {"pe"}, obj)
        quarter = report(period="2025-03-31", notice_date="2025-04-20")
        with self.assertRaisesRegex(ValueError, "年报"):
            calculate_factors([bar(0)], 2, {"pe"}, quarter)

    def test_reject_same_day_or_unavailable_revisions(self):
        for key in ("notice_date", "update_date"):
            for invalid in ("2024-12-30", "2025-06-12", "2025-06-13", None):
                with self.subTest(key=key, value=invalid), self.assertRaisesRegex(ValueError, key):
                    calculate_factors([bar(0)], 2, {"revenue"}, report(**{key: invalid}))
        for invalid in [report(as_of="2025-06-10"), report(as_of="2025-06-13"),
                        report(period="2024-11-30")]:
            with self.assertRaises(ValueError):
                calculate_factors([bar(0)], 2, {"basic_eps"}, invalid)

    def test_reject_wrong_source_basis_units_or_missing_value(self):
        for invalid in [None, report(kind="history"), report(source="unknown"),
                        report(report="TTM"), report(timezone="UTC"), report(currency="USD"),
                        report(data={}), report(data=None)]:
            with self.assertRaises(ValueError):
                calculate_factors([bar(0)], 2, {"pe"}, invalid)
        for key, value in [("field", "EPSXS"), ("unit", "CNY"), ("value", None),
                           ("value", "PRIVATE"), ("value", True), ("value", float("inf"))]:
            obj = report()
            obj["data"]["basic_eps"][key] = value
            with self.assertRaises(ValueError) as exc:
                calculate_factors([bar(0)], 2, {"pe"}, obj)
            self.assertNotIn("PRIVATE", str(exc.exception))
