#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""quick_card.py 回归：卡面契约校验与渲染文本（不启动 Chrome）。"""
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import quick_card  # noqa: E402


def card(**over):
    data = {
        "name": "测试公司",
        "code": "000000.SZ",
        "date": "2026-10-16 收盘 ｜ FY2025",
        "price": "4.34",
        "price_unit": "CNY",
        "mktcap": "1000.00",
        "amount_unit": "亿元",
        "basics": [
            {"label": "PE TTM", "value": "5.40", "note": "归母口径"},
            {"label": "PB", "value": "0.33", "note": "普通股权益"},
            {"label": "ROA TTM", "value": "0.80%", "note": "归母÷总资产"},
            {"label": "周期", "value": "弱", "note": "门槛不调整"},
        ],
        "core": [
            {"label": "精算穿透回报率", "value": "-12.14%", "tone": "bad", "big": True},
            {"label": "目标回报率门槛", "value": "3.65%"},
            {"label": "可支配现金结余", "value": "-718.23 亿", "tone": "bad"},
        ],
        "quality": {"label": "价值陷阱 · 外推可信度", "value": "3/5 命中 · 低", "tone": "bad"},
        "why_title": "为什么只给这一层",
        "why": "自由现金流基期为负。",
        "verdict": "现金缺口，不达门槛",
        "verdict_color": "red",
        "footer": "来源：测试",
    }
    data.update(over)
    return data


class TestContract(unittest.TestCase):
    def test_minimal_card_passes(self):
        quick_card.normalize(card())

    def test_basics_must_be_four(self):
        data = card()
        data["basics"] = data["basics"][:3]
        with self.assertRaises(ValueError):
            quick_card.normalize(data)

    def test_core_range(self):
        data = card()
        data["core"] = data["core"][:2]
        with self.assertRaises(ValueError):
            quick_card.normalize(data)

    def test_bad_tone_rejected(self):
        data = card()
        data["core"][0]["tone"] = "danger"
        with self.assertRaises(ValueError):
            quick_card.normalize(data)

    def test_bad_verdict_color_rejected(self):
        with self.assertRaises(ValueError):
            quick_card.normalize(card(verdict_color="blue"))

    def test_missing_footer_rejected(self):
        data = card()
        del data["footer"]
        with self.assertRaises(ValueError):
            quick_card.normalize(data)


class TestRender(unittest.TestCase):
    def test_render_contains_core_content(self):
        markup = quick_card.render(card())
        for token in ("测试公司", "000000.SZ", "PE TTM", "-12.14%", "现金缺口，不达门槛", "为什么只给这一层"):
            self.assertIn(token, markup)

    def test_quality_row_optional(self):
        data = card()
        data.pop("quality")
        markup = quick_card.render(data)
        self.assertNotIn("外推可信度", markup)

    def test_html_escaped(self):
        data = card(name="<script>x</script>")
        markup = quick_card.render(data)
        self.assertNotIn("<script>x</script>", markup)
        self.assertIn("&lt;script&gt;", markup)

    def test_tone_color_applied(self):
        markup = quick_card.render(card())
        self.assertIn(quick_card.TONES["bad"], markup)
        self.assertIn(quick_card.TONES["flat"], markup)


if __name__ == "__main__":
    unittest.main()
