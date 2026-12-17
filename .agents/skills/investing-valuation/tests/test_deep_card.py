#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""深度估值卡：门禁 / 装配 / 渲染器校验 的回归测试。"""
import copy
import json
import pathlib
import sys
import unittest

SKILL = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "scripts"))

import build_inputs  # noqa: E402
import deep_card  # noqa: E402
import merge_card  # noqa: E402

from test_valuation_policy import modern_facts
FACTS = modern_facts()


def engine_outputs():
    dcf = {
        "meta": {"g": 0.02, "g_start": 0.18, "years": 5},
        "wacc": 0.11677963323773158,
        "main": {"per": 317.9684737144811},
        "scan": {
            "0": {"per": 241.86944012217515},
            "3": {"per": 286.646990413816},
            "5": {"per": 317.9684737144811},
            "7": {"per": 350.0853941425548},
            "10": {"per": 399.88990631382325},
        },
    }
    epv = {
        "steps": {"C": 697.4326749927559, "s1": {"window": [2021, 2025]}},
        "epv": {"per": 213.95098336682108},
        "reverse": {"implied_cap_rate": 0.06928270582178135},
    }
    pen = {
        "precise_return_pct": "2.0292456572524942476557160878828503641354114033685",
        "hurdle_pct": "3.648",
        "target_price": "154.08471684729739764271747706785897775918556982814",
        "payout_pct": "50",
        "buyback_average": "0",
    }
    return dcf, epv, pen


class GateTests(unittest.TestCase):
    def test_build_passes_and_dual_rf(self):
        result = build_inputs.build(copy.deepcopy(FACTS))
        self.assertEqual(len(result["gate"]["checks"]), 11)
        gate = result["gate"]["rf_dual_track"]
        self.assertNotEqual(gate["penetration_hurdle_rf_pct"], gate["wacc_rf"])
        self.assertEqual(result["dcf"]["g"], 0.02)
        self.assertEqual(result["pen"]["quote"]["market_cap"], "12817.48163022")
        self.assertEqual(result["dcf"]["shares"], result["epv"]["bridge"]["shares"])

    def test_bridge_share_mismatch_rejected(self):
        facts = copy.deepcopy(FACTS)
        facts["bridge"]["shares"] = "46.00"
        with self.assertRaises(build_inputs.GateError):
            build_inputs.build(facts)

    def test_bridge_component_mismatch_rejected(self):
        facts = copy.deepcopy(FACTS)
        facts["bridge"]["cash"] = "3000.00"
        with self.assertRaises(build_inputs.GateError):
            build_inputs.build(facts)

    def test_market_cap_mismatch_rejected(self):
        facts = copy.deepcopy(FACTS)
        facts["quote"]["market_cap"] = "10000"
        with self.assertRaises(build_inputs.GateError):
            build_inputs.build(facts)

    def test_weight_mismatch_rejected(self):
        facts = copy.deepcopy(FACTS)
        facts["wacc"]["we"] = "0.80"
        with self.assertRaises(build_inputs.GateError):
            build_inputs.build(facts)

    def test_g_requires_evidence(self):
        facts = copy.deepcopy(FACTS)
        facts["dcf"]["g"] = "0.05"
        del facts["dcf"]["g_source"]
        with self.assertRaises(ValueError):
            build_inputs.build(facts)

    def test_tax_normalization_mismatch_rejected(self):
        facts = copy.deepcopy(FACTS)
        facts["epv"]["normalization"]["tax_rate"] = "0.25"
        with self.assertRaises(build_inputs.GateError):
            build_inputs.build(facts)


class MergeTests(unittest.TestCase):
    def test_card_matches_contract(self):
        dcf, epv, pen = engine_outputs()
        card = merge_card.build_card(copy.deepcopy(FACTS), dcf, epv, pen)
        self.assertEqual([row["value"] for row in card["core"]], ["2.03%", "697.43", "5"])
        # DCF 主结果保留四位有效数字，末尾 0 不省略；价格轴仍使用整数标签。
        self.assertEqual([model["value"] for model in card["models"]], ["154.08", "213.95", "318.0"])
        self.assertEqual(card["models"][0]["rows"][0], ["股息支付率", "50%"])
        self.assertEqual(card["models"][1]["rows"][0], ["市价溢价", "+29%"])
        self.assertEqual([m["display"] for m in card["price_axis"]["markers"]],
                         ["154 ①", "214 ②", "242", "277 现价", "287", "318", "350", "400"])
        self.assertEqual(len(card["quality"]["credibility"]["axes"]), 5)
        self.assertEqual(card["quality"]["traps"]["hits"], 0)

    def test_missing_target_price_rejected(self):
        dcf, epv, pen = engine_outputs()
        pen["target_price"] = None
        with self.assertRaises(ValueError):
            merge_card.build_card(copy.deepcopy(FACTS), dcf, epv, pen)


class RendererValidationTests(unittest.TestCase):
    def test_builder_output_is_valid(self):
        dcf, epv, pen = engine_outputs()
        card = merge_card.build_card(copy.deepcopy(FACTS), dcf, epv, pen)
        deep_card.validate(copy.deepcopy(card))

    def test_basics_must_be_four(self):
        dcf, epv, pen = engine_outputs()
        card = merge_card.build_card(copy.deepcopy(FACTS), dcf, epv, pen)
        card["basics"] = card["basics"][:3]
        with self.assertRaises(ValueError):
            deep_card.validate(card)

    def test_radar_axes_must_be_five(self):
        dcf, epv, pen = engine_outputs()
        card = merge_card.build_card(copy.deepcopy(FACTS), dcf, epv, pen)
        card["quality"]["credibility"]["axes"] = card["quality"]["credibility"]["axes"][:4]
        with self.assertRaises(ValueError):
            deep_card.validate(card)


if __name__ == "__main__":
    unittest.main()
