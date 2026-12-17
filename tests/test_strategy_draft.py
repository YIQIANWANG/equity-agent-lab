"""Deterministic drafts and CLI parity using the checked-in synthetic bars."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from equity_agent_lab.backtest import parse_strategy
from equity_agent_lab.workbench import strategy_draft

ROOT = Path(__file__).resolve().parents[1]
RULE = "连续下跌3天买入，持有5天卖出"
SAMPLE = "用合成样本回测" + RULE


class StrategyDraftTests(unittest.TestCase):
    def test_explicit_sample_reproduces_cli_numbers_and_fingerprint(self):
        result = strategy_draft.preview(SAMPLE)
        self.assertTrue(result["executed"])
        self.assertEqual(result["source"], "sample")
        self.assertEqual(result["symbol"], "600001.SH")
        self.assertEqual(result["summary"], dict(return_pct=3.7972, max_drawdown_pct=0.8904))
        self.assertEqual(result["fills"], 2)
        self.assertNotIn("equity_curve", json.dumps(result))
        self.assertNotIn("orders", json.dumps(result))
        with tempfile.TemporaryDirectory() as scratch:
            config = Path(scratch) / "strategy.json"
            config.write_text(json.dumps(result["definition"]))
            cli = subprocess.run([sys.executable, "-B", "-m", "equity_agent_lab", "backtest",
                                  "--strategy", str(config), "--stdin"],
                                 cwd=ROOT, input=(ROOT / "examples/backtest.json").read_bytes(),
                                 capture_output=True, check=True, timeout=10)
        actual = json.loads(cli.stdout)
        self.assertEqual(actual["run_sha256"], result["run_sha256"])
        self.assertEqual(result["summary"], {key: actual["metrics"][key] for key in result["summary"]})

    def test_preview_only_keeps_definition_and_fractional_basis_points(self):
        for modifier in ("只预览", "仅预览"):
            out = strategy_draft.preview(modifier + "合成样本回测，连跌3天买入，持有5天卖出，佣金万分之2.5")
            self.assertFalse(out["executed"])
            self.assertIsNone(out["summary"])
            self.assertEqual(out["gaps"], [])
            self.assertEqual(out["definition"]["entry"]["consecutive_down"], 3)
            self.assertEqual(out["definition"]["costs"]["commission_bps"], 2.5)

    def test_cross_cost_parameters_zero_fills_and_version(self):
        out = strategy_draft.preview("用合成数据回测5日均线上穿20日均线买入，MA5下穿MA20卖出，"
                                     "初始资金10万元，仓位80%，佣金万分之二，最低佣金1元，"
                                     "印花税0.05%，过户费0.1BP，滑点4个基点，版本V2")
        self.assertTrue(out["executed"])
        self.assertEqual(out["fills"], 0)
        self.assertIn("没有成交", str(out["assumptions"]))
        spec = parse_strategy(out["definition"])
        self.assertEqual(spec.version, 2)
        self.assertEqual(spec.entry.sma_cross_above.fast, 5)
        self.assertEqual(spec.exit.sma_cross_below.slow, 20)
        self.assertEqual(spec.initial_cash, 100000)
        self.assertEqual(spec.position_pct, 80)
        self.assertEqual(spec.costs.commission_bps, 2)
        self.assertEqual(spec.costs.minimum_commission, 1)
        self.assertEqual(spec.costs.sell_tax_bps, 5)
        self.assertEqual(spec.costs.slippage_bps, 4)
        self.assertEqual(out["definition"]["costs"]["transfer_bps"], .1)

    @patch.object(strategy_draft, "run_backtest", side_effect=AssertionError)
    def test_real_parameters_are_preview_only_and_portfolio_requires_lab(self, _run):
        online = strategy_draft.preview(
            "回测600519.SH 从2024-01-01至2025-01-01，连跌三日后买入，持有五日卖出，基准沪深300")
        self.assertEqual(online["symbol"], "600519.SH")
        self.assertEqual(online["source"], "online")
        self.assertEqual(online["start"], "2024-01-01")
        self.assertEqual(online["end"], "2025-01-01")
        self.assertEqual(online["benchmark"], "000300.SH")
        self.assertEqual(online["definition"]["entry"], {"consecutive_down": 3})
        self.assertIn("未回测", str(online["assumptions"]))
        portfolio = strategy_draft.preview("组合" + SAMPLE)
        self.assertEqual(portfolio["mode"], "portfolio")
        self.assertIn("实验室", str(portfolio["gaps"]))
        bare = strategy_draft.preview("生成策略" + RULE)
        self.assertEqual(bare["source"], "unspecified")
        for item in (bare, portfolio, online):
            self.assertIsNone(item["summary"])
            self.assertFalse(item["executed"])

    @patch.object(strategy_draft, "run_backtest", side_effect=AssertionError)
    def test_ambiguous_unsupported_and_negative_instructions_never_execute(self, _run):
        for message in [
                SAMPLE + "用贵州茅台", SAMPLE + "600519", SAMPLE + "000001.SH", SAMPLE + "在线",
                SAMPLE + "2025年1月6日至2025年1月17日", SAMPLE + "600519和600001",
                SAMPLE + "基准上证综指", "不要" + SAMPLE, "仅预览" + SAMPLE, "用合成数据设计策略" + RULE,
                SAMPLE + "仓位90% 满仓", SAMPLE + "仓位0%", SAMPLE + "成本5%", SAMPLE + "初始资金-1元",
                SAMPLE + "佣金3bp 佣金2bp", SAMPLE + "加上止损5%", SAMPLE + "或RSI低于20",
                SAMPLE + "当日开盘成交", SAMPLE + "或MA5下穿MA20卖出", SAMPLE + "如果大盘涨",
                "用合成样本回测连跌3天买入", "合成样本回测 MA20上穿MA5买入，持有5日",
                "合成数据回测连续下跌3天卖出，持有5天买入", "合成样本回测连跌0日买入持有1天",
                "合成数据回测" + RULE + "附加条件" * 800]:
            with self.subTest(message=message[:55]):
                result = strategy_draft.preview(message)
                self.assertFalse(result["executed"])
                self.assertIsNone(result["summary"])
                self.assertIn("未回测", str(result))
