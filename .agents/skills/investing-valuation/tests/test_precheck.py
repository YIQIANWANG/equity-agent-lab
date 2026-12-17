#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""precheck.py 回归：四项判据 + 三种裁决 + 缺字段拒绝。"""
import copy
import pathlib
import sys
import unittest
from decimal import Decimal

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import precheck  # noqa: E402


def pack(**over):
    """基线：三引擎全部可行的健康公司（虚构数值，非真实标的）。"""
    data = {
        "company": "测试公司",
        "company_type": "non_financial",
        "code": "000000.SZ",
        "quote": {"price": "10", "shares": "100", "market_cap": "1000"},
        "bridge": {"netcash": "200", "minority": "50"},
        "wacc": {
            "rf": "0.05", "erp": "0.051", "beta": "1.0",
            "kd_pretax": "0.04", "tax_effective": "0.25",
            "we": "0.9", "wd": "0.1",
        },
        "dcf": {"fcff0": "80", "g": "0.02"},
    }
    for key, value in over.items():
        node, _, leaf = key.partition("__")
        if leaf:
            data[node][leaf] = value
        else:
            data[key] = value
    return copy.deepcopy(data)


class TestVerdicts(unittest.TestCase):
    def test_healthy_is_full(self):
        r = precheck.evaluate(pack())
        self.assertEqual(r["verdict"], "full")
        self.assertFalse(any(c["hit"] for c in r["checks"]))

    def test_negative_fcff_is_penetration_only(self):
        r = precheck.evaluate(pack(dcf__fcff0="-1"))
        self.assertEqual(r["verdict"], "penetration_only")
        self.assertTrue(r["checks"][2]["hit"])

    def test_negative_cash_base_is_penetration_only(self):
        data = pack()
        data["penetration"] = {"cash_base": {"amount": "-100"}}
        r = precheck.evaluate(data)
        self.assertEqual(r["verdict"], "penetration_only")
        self.assertTrue(r["checks"][0]["hit"])

    def test_narrow_spread_alone_is_conditional(self):
        # WACC=2.224%，高于 g=2% 但利差不足 2 个百分点，仅条件通过。
        data = pack(wacc__we="0.2", wacc__wd="0.8", wacc__kd_pretax="0.01",
                    wacc__beta="1.2", wacc__rf="0.02")
        r = precheck.evaluate(data)
        self.assertEqual(r["verdict"], "conditional")
        self.assertTrue(r["checks"][1]["hit"])
        self.assertFalse(r["checks"][3]["hit"])

    def test_net_debt_over_mcap_alone_is_conditional(self):
        data = pack(bridge__netcash="-2000")
        r = precheck.evaluate(data)
        self.assertEqual(r["verdict"], "conditional")
        self.assertTrue(r["checks"][3]["hit"])
        self.assertFalse(r["checks"][1]["hit"])

    def test_narrow_spread_plus_big_net_debt_is_penetration_only(self):
        data = pack(wacc__we="0.2", wacc__wd="0.8", wacc__kd_pretax="0.01",
                    wacc__beta="0.2", wacc__rf="0.02", bridge__netcash="-2000")
        r = precheck.evaluate(data)
        self.assertEqual(r["verdict"], "penetration_only")
        self.assertTrue(r["checks"][1]["hit"] and r["checks"][3]["hit"])

    def test_net_cash_keeps_p4_clear(self):
        r = precheck.evaluate(pack())
        self.assertFalse(r["checks"][3]["hit"])
        self.assertIn("净现金", r["checks"][3]["detail"])


class TestGuards(unittest.TestCase):
    def test_missing_wacc_rejected(self):
        data = pack()
        del data["wacc"]["beta"]
        with self.assertRaises(ValueError):
            precheck.evaluate(data)

    def test_missing_fcff_rejected(self):
        data = pack()
        del data["dcf"]["fcff0"]
        with self.assertRaises(ValueError):
            precheck.evaluate(data)

    def test_wacc_math_matches_formula(self):
        r = precheck.evaluate(pack())
        ke = Decimal("0.05") + Decimal("1.0") * Decimal("0.051")
        kd_after = Decimal("0.04") * (Decimal("1") - Decimal("0.25"))
        expect = ke * Decimal("0.9") + kd_after * Decimal("0.1")
        self.assertAlmostEqual(float(Decimal(r["wacc"])), float(expect), places=12)


if __name__ == "__main__":
    unittest.main()
