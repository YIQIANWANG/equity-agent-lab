import json
import math
import unittest
from decimal import Decimal

from equity_agent_lab.research.performance import compare_performance


def curve(*values):
    return [{"date": f"2025-01-{i:02d}", "equity": value} for i, value in enumerate(values, 6)]


def index(prior, *values):
    return [{"date": "2025-01-03", "close": prior}] + [
        {"date": f"2025-01-{i:02d}", "close": value} for i, value in enumerate(values, 6)
    ]


class PerformanceTests(unittest.TestCase):
    def test_independent_accounts_and_sample_statistics(self):
        # 200 -> 220 -> 198 gives +10%, -10%; the benchmark returns 0%, +5%.
        result = compare_performance({"a": curve(120, 98), "b": curve(100, 100)},
                                     Decimal(100), index(4000, 4000, 4200))
        portfolio, benchmark = result["portfolio"], result["benchmark"]
        self.assertEqual((portfolio["initial_equity"], portfolio["final_equity"]), (200, 198))
        self.assertEqual((portfolio["return_pct"], portfolio["max_drawdown_pct"]), (-1, 10))
        self.assertEqual((benchmark["return_pct"], benchmark["max_drawdown_pct"]), (5, 0))
        self.assertEqual(result["excess_return_pp"], -6)
        # Two observations x,y have annualized sample deviation |x-y| * sqrt(126).
        scale = math.sqrt(126)
        self.assertAlmostEqual(portfolio["volatility_pct"], 20 * scale, places=6)
        self.assertAlmostEqual(benchmark["volatility_pct"], 5 * scale, places=6)
        self.assertEqual(portfolio["sharpe"], 0)
        self.assertAlmostEqual(benchmark["sharpe"], scale, places=6)
        self.assertAlmostEqual(result["tracking_error_pct"], 25 * scale, places=6)
        self.assertAlmostEqual(result["information_ratio"], -scale / 5, places=6)
        self.assertEqual(set(benchmark), {"return_pct", "max_drawdown_pct", "volatility_pct", "sharpe"})
        self.assertNotIn("2025-01", json.dumps(result, allow_nan=False))

    def test_one_return_includes_first_day_drawdown_but_no_sample_variance(self):
        result = compare_performance({"a": curve(90)}, Decimal(100), index(4000, 3800))
        for key, loss in (("portfolio", 10), ("benchmark", 5)):
            self.assertEqual(result[key]["return_pct"], -loss)
            self.assertEqual(result[key]["max_drawdown_pct"], loss)
            self.assertIsNone(result[key]["volatility_pct"])
            self.assertIsNone(result[key]["sharpe"])
        self.assertIsNone(result["tracking_error_pct"])
        self.assertIsNone(result["information_ratio"])

    def test_cash_and_constant_growth_have_zero_volatility(self):
        result = compare_performance({"a": curve(100, 100)}, Decimal(100), index(100, 101, 102.01))
        self.assertEqual(result["portfolio"]["return_pct"], 0)
        self.assertEqual(result["excess_return_pp"], -2.01)
        for key in ("portfolio", "benchmark"):
            self.assertEqual(result[key]["volatility_pct"], 0)
            self.assertIsNone(result[key]["sharpe"])
        self.assertEqual(result["tracking_error_pct"], 0)
        self.assertIsNone(result["information_ratio"])

    def test_constant_active_return_does_not_imply_zero_portfolio_volatility(self):
        # 0 - 1/15 and 1/10 - 1/6 are both -1/15, despite recurring decimals.
        result = compare_performance({"a": curve(100, 110)}, Decimal(100), index(180, 192, 224))
        self.assertGreater(result["portfolio"]["volatility_pct"], 0)
        self.assertEqual(result["tracking_error_pct"], 0)
        self.assertIsNone(result["information_ratio"])

    def test_excess_is_rounded_once(self):
        result = compare_performance({"a": curve(1_000_000_004.9)}, Decimal(10**9),
                                     index(10**9, 999_999_995.1))
        self.assertEqual(result["excess_return_pp"], 0.000001)

    def test_dates_must_match_without_sorting_filling_or_truncation(self):
        series, baseline = curve(100, 101), index(10, 11, 12)
        for bad in ([], series[:1], series[::-1], [series[0]] * 2, series + series,
                    [series[0], {}], [series[0], {"date": "2025-01-08", "equity": 100}]):
            with self.assertRaises(ValueError):
                compare_performance({"a": series, "b": bad}, Decimal(100), baseline)
        for bad in ([], baseline[:1], baseline[1:], baseline[::-1], [baseline[1]] + baseline[1:],
                    [{"date": "2025-02-30", "close": 10}] + baseline[1:], [None] + baseline[1:]):
            with self.assertRaises(ValueError):
                compare_performance({"a": series}, Decimal(100), bad)

    def test_empty_curves_and_nonpositive_nonfinite_or_missing_values(self):
        with self.assertRaises(ValueError):
            compare_performance({}, Decimal(100), index(10, 11))
        for value in (0, -1, "1", True, None, float("inf"), Decimal("NaN"), Decimal("1e999999")):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    compare_performance({"a": curve(100)}, value, index(10, 11))
                with self.assertRaises(ValueError):
                    compare_performance({"a": curve(value)}, Decimal(100), index(10, 11))
                with self.assertRaises(ValueError):
                    compare_performance({"a": curve(100)}, Decimal(100), index(value, 11))
