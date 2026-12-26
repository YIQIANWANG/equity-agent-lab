"""The workbench parses rules only. Fixture runs belong to isolated CLI tests."""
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
ONLINE = "回测 600519.SH 2025-01-06 至 2025-01-17 "


class StrategyDraftTests(unittest.TestCase):
    @patch.object(strategy_draft, "read_json", side_effect=AssertionError)
    def test_sample_requests_have_no_fixture_access_or_results(self, _read):
        for phrase in ("合成样本", "合成数据", "模拟行情", "虚构行情"):
            with self.subTest(phrase=phrase):
                result = strategy_draft.preview("用" + phrase + ONLINE + RULE)
                self.assertFalse(result["executed"])
                self.assertIsNone(result["summary"])
                self.assertIsNone(result["definition"])
                self.assertIn("仅支持真实行情", str(result["gaps"]))
                self.assertNotIn("run_sha256", result)

    def test_previewed_rules_can_be_reused_in_isolated_cli_tests(self):
        result = strategy_draft.preview("预览策略 " + RULE)
        self.assertFalse(result["executed"])
        self.assertIsNone(result["summary"])
        with tempfile.TemporaryDirectory() as scratch:
            config = Path(scratch) / "strategy.json"
            config.write_text(json.dumps(result["definition"]))
            cli = subprocess.run([sys.executable, "-B", "-m", "equity_agent_lab", "backtest",
                                  "--strategy", str(config), "--stdin"],
                                 cwd=ROOT, input=(ROOT / "tests/fixtures/backtest.json").read_bytes(),
                                 capture_output=True, check=True, timeout=10)
        actual = json.loads(cli.stdout)
        self.assertEqual(actual["metrics"]["fills"], 2)
        self.assertEqual(actual["metrics"]["return_pct"], 3.7972)
        self.assertEqual(actual["metrics"]["max_drawdown_pct"], 0.8904)

    def test_preview_only_keeps_definition_and_fractional_basis_points(self):
        for modifier in ("只预览", "仅预览"):
            out = strategy_draft.preview(modifier + ONLINE + "，连跌3天买入，持有5天卖出，佣金万分之2.5")
            self.assertFalse(out["executed"])
            self.assertIsNone(out["summary"])
            self.assertEqual(out["gaps"], [])
            self.assertEqual(out["definition"]["entry"]["consecutive_down"], 3)
            self.assertEqual(out["definition"]["costs"]["commission_bps"], 2.5)

    def test_cross_cost_parameters_and_version(self):
        out = strategy_draft.preview(ONLINE + "5日均线上穿20日均线买入，MA5下穿MA20卖出，"
                                     "初始资金10万元，仓位80%，佣金万分之二，最低佣金1元，"
                                     "印花税0.05%，过户费0.1BP，滑点4个基点，版本V2")
        self.assertFalse(out["executed"])
        self.assertIsNone(out["summary"])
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

    @patch("equity_agent_lab.market.get_history", side_effect=AssertionError)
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
        portfolio = strategy_draft.preview("组合回测" + RULE)
        self.assertEqual(portfolio["mode"], "portfolio")
        self.assertIn("实验室", str(portfolio["gaps"]))
        bare = strategy_draft.preview("生成策略" + RULE)
        self.assertEqual(bare["source"], "unspecified")
        for item in (bare, portfolio, online):
            self.assertIsNone(item["summary"])
            self.assertFalse(item["executed"])

    @patch("equity_agent_lab.market.get_history", side_effect=AssertionError)
    def test_ambiguous_unsupported_and_negative_instructions_never_execute(self, _run):
        request = "回测" + RULE
        for message in [
                request + "用贵州茅台", request + "600519", request + "000001.SH", request + "在线",
                request + "2025年1月6日至2025年1月17日", request + "600519和600001",
                request + "基准上证综指", "不要" + request, "仅预览" + request, "用合成数据设计策略" + RULE,
                request + "仓位90% 满仓", request + "仓位0%", request + "成本5%", request + "初始资金-1元",
                request + "佣金3bp 佣金2bp", request + "加上止损5%", request + "或RSI低于20",
                request + "当日开盘成交", request + "或MA5下穿MA20卖出", request + "如果大盘涨",
                "回测连跌3天买入", "回测 MA20上穿MA5买入，持有5日",
                "回测连续下跌3天卖出，持有5天买入", "回测连跌0日买入持有1天",
                "回测" + RULE + "附加条件" * 800]:
            with self.subTest(message=message[:55]):
                result = strategy_draft.preview(message)
                self.assertFalse(result["executed"])
                self.assertIsNone(result["summary"])
                self.assertIn("未回测", str(result))
