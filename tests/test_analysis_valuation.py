import json
import unittest
from copy import deepcopy
from decimal import Decimal, localcontext

from equity_agent_lab.analysis.valuation import value_company


PERIOD = "2024-12-31"
CUTOFF = "2025-04-01"


def spec(model="dcf"):
    result = {
        "model": model, "currency": "CNY", "period": PERIOD,
        "terminal_growth_pct": 2, "sensitivity_pp": 1,
        "sources": {
            "facts": {"date": "2025-03-01", "locator": "合成年报第 12 页"},
            "discount": {"date": "2025-03-21", "locator": "合成人民币资本成本表第 2 行"},
            "growth": {"date": "2025-03-31", "locator": "合成再投资情景第 3 行"},
        },
    }
    if model == "dcf":
        result.update(fcff_ttm=100, net_debt=140, minority_interest=35, shares=100,
                      growth_pct=10, years=2, wacc_pct=10)
    else:
        result.update(dividend_per_share=2, sustainable=True, ke_pct=10)
    return result


def value(data, company_type="non_financial"):
    return value_company(data, company_type, as_of=CUTOFF, period=PERIOD)


class ValuationTest(unittest.TestCase):
    def test_dcf_terminal_cash_flow_discounted_once_and_equity_bridge(self):
        result = value(spec())
        low, base, high = result["scenarios"]
        # Explicit PV is 100 + 100. Terminal PV is 100 * 1.02 / .08 = 1275.
        # Equity per share is (1475 - 140 - 35) / 100 = 13.
        self.assertEqual(base["value_per_share"], 13)
        self.assertAlmostEqual(base["terminal_share_pct"], 1275 / 1475 * 100, places=6)
        self.assertEqual([r["discount_pct"] for r in (low, base, high)], [11, 10, 9])
        self.assertLess(low["value_per_share"], base["value_per_share"])
        self.assertGreater(high["value_per_share"], base["value_per_share"])
        cash_rich = value(dict(spec(), net_debt=-60))
        self.assertEqual(cash_rich["scenarios"][1]["value_per_share"], 15)

    def test_ddm_uses_next_annual_dividend_per_share(self):
        for company_type in ("financial", "non_financial"):
            result = value(spec("ddm"), company_type)
            self.assertEqual([r["scenario"] for r in result["scenarios"]], ["low", "base", "high"])
            for row, spread in zip(result["scenarios"], (0.09, 0.08, 0.07)):
                self.assertAlmostEqual(row["value_per_share"], 2.04 / spread, places=6)
                self.assertNotIn("terminal_share_pct", row)
            self.assertNotIn("dividend_per_share", json.dumps(result, allow_nan=False))

    def test_reproducible_id_without_raw_figures(self):
        inputs = spec()
        before = deepcopy(inputs)
        result = value(inputs)
        self.assertEqual(inputs, before)
        self.assertEqual(result["sources"], inputs["sources"])
        self.assertEqual(result["assumptions"]["wacc_pct"], 10)
        self.assertTrue(result["limitations"] and result["invalidation_conditions"])
        self.assertEqual(len(result["input_sha256"]), 64)
        for field in ("fcff_ttm", "shares", "net_debt", "minority_interest"):
            self.assertNotIn(field, json.dumps(result, allow_nan=False))
        with localcontext() as ctx:
            ctx.prec = 5
            self.assertEqual(result, value(dict(inputs, fcff_ttm=Decimal("100.00"))))
        changed = value(dict(inputs, minority_interest=36))
        self.assertNotEqual(result["input_sha256"], changed["input_sha256"])
        inputs["sources"]["facts"]["locator"] = "其他出处"
        self.assertNotEqual(result["sources"], inputs["sources"])
        self.assertNotEqual(result["input_sha256"], value(inputs)["input_sha256"])

    def test_model_applicability(self):
        for kind in ("financial", "unknown"):
            with self.assertRaises(ValueError):
                value(spec(), kind)
        for changes in (dict(fcff_ttm=0), dict(fcff_ttm=-1), dict(shares=0), dict(shares=1.5),
                        dict(years=2.5), dict(years=0), dict(minority_interest=-1), dict(growth_pct=-100)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                value(dict(spec(), **changes))
        for changes in (dict(sustainable=1), dict(sustainable=False), dict(dividend_per_share=0)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                value(dict(spec("ddm"), **changes))

    def test_all_fields_explicit_and_model_specific(self):
        for model in ("dcf", "ddm"):
            inputs = spec(model)
            for key in inputs:
                reduced = inputs.copy()
                del reduced[key]
                with self.subTest(missing=key), self.assertRaises(ValueError):
                    value(reduced)
        for change in (dict(currency="USD"), dict(period="2024-06-30"), dict(ke_pct=10),
                       dict(model="other"), dict(wacc_pct=True), dict(growth_pct=float("nan")),
                       dict(shares="PRIVATE_VALUE"), dict(fcff_ttm=Decimal("1e999999"))):
            with self.subTest(change=change), self.assertRaises(ValueError) as error:
                value(dict(spec(), **change))
            self.assertNotIn("PRIVATE_VALUE", str(error.exception))

    def test_dates_and_locators(self):
        for name in ("facts", "growth", "discount"):
            for change in (dict(date=CUTOFF), dict(date="2025-04-03"), dict(date="2025-02-29"),
                           dict(locator=" "), dict(locator="line\nbreak"), dict(extra="secret")):
                inputs = spec()
                inputs["sources"][name].update(change)
                with self.subTest(name=name, change=change), self.assertRaises(ValueError):
                    value(inputs)
        inputs = spec()
        inputs["sources"]["facts"]["date"] = "2024-12-30"
        with self.assertRaises(ValueError):
            value(inputs)

    def test_every_discount_scenario_must_be_valid(self):
        for model in ("dcf", "ddm"):
            for changes in (dict(terminal_growth_pct=9), dict(terminal_growth_pct=-100),
                            dict(sensitivity_pp=0), dict(sensitivity_pp=10, terminal_growth_pct=-1)):
                with self.subTest(model=model, changes=changes), self.assertRaises(ValueError):
                    value(dict(spec(model), **changes))
