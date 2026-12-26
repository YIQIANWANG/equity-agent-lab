"""Offline renderer regression tests; fixtures are not company data."""
import importlib.util
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "combo_card.py"
spec = importlib.util.spec_from_file_location("combo_card_under_test", SCRIPT)
card = importlib.util.module_from_spec(spec)
spec.loader.exec_module(card)


def fixture():
    return {
        "name": "离线测试，非真实公司", "price": "10.00",
        "sections": [{"title": "测试", "metrics": [
            {"label": "未核验数据", "value": "未取得"}
        ]}],
        "verdict": "测试，不作判断",
    }


class TestUnknownStatus(unittest.TestCase):
    def test_missing_status_is_neutral_not_green(self):
        html = card.render(fixture())
        self.assertIn('class="metric unknown"', html)
        self.assertNotIn('class="metric ok"', html)


class TestRadarBlock(unittest.TestCase):
    def test_radar_block_renders_static_chart_and_axes(self):
        data = fixture()
        data["radar"] = {
            "label": "外推可信度", "level": "中", "sub": "5 维评分",
            "notes": ["评级规则：≥4项“高”→高；任2项“低”→低；其余→中",
                      "轴环：内圈 = 低 ｜ 中圈 = 中 ｜ 外圈 = 高"],
            "border": "#d99a2b",
            "axes": [
                {"name": "收入波动率", "level": 1, "note": "32% · 低"},
                {"name": "利润调整", "level": 2, "note": "10.7% · 中"},
                {"name": "粗精算差异", "level": 3, "note": "0.79pct · 高"},
                {"name": "经营模式", "level": 2, "note": "有调整 · 中"},
                {"name": "收入敏感性", "level": 3, "note": "≈0.07 · 正常"},
            ],
        }
        html = card.render(data)
        self.assertIn('class="radar-card"', html)
        self.assertIn("<svg", html)
        self.assertIn("收入波动率", html)
        self.assertIn("外推可信度", html)
        self.assertIn("border-color:#d99a2b", html)

    def test_radar_axis_level_must_be_one_of_three_tiers(self):
        data = fixture()
        data["radar"] = {"label": "外推可信度", "level": "中",
                         "axes": [{"name": "a", "level": 5},
                                  {"name": "b", "level": 2},
                                  {"name": "c", "level": 3}]}
        with self.assertRaises(ValueError):
            card.render(data)

    def test_radar_axis_text_is_escaped(self):
        data = fixture()
        data["radar"] = {"label": "外推可信度", "level": "中",
                         "axes": [{"name": "<script>x</script>", "level": 1},
                                  {"name": "b", "level": 2},
                                  {"name": "c", "level": 3}]}
        html = card.render(data)
        self.assertNotIn("<script>x</script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_radar_absent_keeps_previous_layout(self):
        html = card.render(fixture())
        self.assertNotIn('class="radar-card"', html)


class TestInputContract(unittest.TestCase):
    def test_legacy_sections_are_not_silently_dropped(self):
        data = {"name": "旧格式离线测试", "price": "10", "sec1": [
            {"label": "旧资产指标", "value": "A", "status": "warn"}
        ], "sec2": [{"label": "旧现金指标", "value": "B", "status": "unknown"}]}
        html = card.render(data)
        self.assertIn("旧资产指标", html)
        self.assertIn("旧现金指标", html)

    def test_invalid_status_is_rejected(self):
        data = fixture()
        data["sections"][0]["metrics"][0]["status"] = "typo"
        with self.assertRaises(ValueError):
            card.render(data)

    def test_empty_sections_are_rejected(self):
        data = fixture()
        data["sections"] = []
        with self.assertRaises(ValueError):
            card.render(data)

    def test_nonfinite_ratio_is_rejected(self):
        data = fixture()
        data["v_ratio"] = float("nan")
        with self.assertRaises(ValueError):
            card.render(data)

    def test_missing_value_cannot_appear_verified(self):
        data = fixture()
        data["sections"][0]["metrics"][0].update(value=None, status="ok")
        html = card.render(data)
        self.assertIn('class="metric unknown"', html)
        self.assertNotIn('class="metric ok"', html)

    def test_mixed_legacy_and_sections_is_rejected_instead_of_dropping(self):
        data = fixture()
        data["sec1"] = [{"label": "会被遗漏的指标", "value": "1"}]
        with self.assertRaises(ValueError):
            card.render(data)

    def test_display_text_is_not_executed_as_html(self):
        data = fixture()
        data["sections"][0]["metrics"][0]["label"] = "<script>not_text</script>"
        output = card.render(data)
        self.assertNotIn("<script>not_text</script>", output)
        self.assertIn("&lt;script&gt;not_text&lt;/script&gt;", output)

    def test_non_scalar_metric_and_null_label_are_rejected(self):
        for change in ({'label': None}, {'value': ['wrong']}, {'value': float('inf')}):
            data = fixture()
            data['sections'][0]['metrics'][0].update(change)
            with self.assertRaises(ValueError):
                card.render(data)

    def test_cash_only_card_title_does_not_require_editing_source(self):
        data = fixture()
        data['card_title'] = '现金回报估值卡'
        self.assertIn('· 现金回报估值卡</div>', card.render(data))

    def test_bundled_renderer_preserves_sections_in_isolation(self):
        # Exercise the shipped renderer without any sibling packages.
        with tempfile.TemporaryDirectory() as tmp:
            run = subprocess.run(
                [sys.executable, "-I", "-B", "-c",
                 ("import json, runpy, sys; render = runpy.run_path(sys.argv[1])['render']; "
                  "print(render(json.load(sys.stdin)))"), str(SCRIPT)],
                cwd=tmp, input=json.dumps(fixture()), text=True, capture_output=True, check=True)
        self.assertIn("未核验数据", run.stdout)
        self.assertIn("未取得", run.stdout)
        self.assertIn('class="metric unknown"', run.stdout)

    def test_wrong_label_array_is_rejected(self):
        data = fixture()
        data["pos_labels"] = ["只有一个标签"]
        with self.assertRaises(ValueError):
            card.render(data)


class TestBarsAndDefaults(unittest.TestCase):
    def test_value_bar_labels_are_keys_not_false_axis_endpoints(self):
        data = fixture()
        data.update(v_ratio=160, v_labels=['5%门槛价16', '现价10'])
        output = card.render(data)
        self.assertIn('class="chart-legend value-legend"', output)
        self.assertIn('色带终点：5%门槛价16', output)
        self.assertIn('黑色竖线：现价10', output)
        self.assertNotIn('<div class="labels"><span>5%门槛价16</span>', output)

    def test_range_current_label_is_legend_not_fixed_midpoint(self):
        data = fixture()
        data.update(pos_pct=100, pos_labels=['低点', '现价等于高点', '高点'])
        output = card.render(data)
        self.assertIn('<div class="poslabels"><span>低点</span><span>高点</span></div>', output)
        self.assertIn('黑色圆点：现价等于高点', output)
        self.assertNotIn('<span>低点</span><span>现价等于高点</span><span>高点</span>', output)

    def test_absent_chart_inputs_do_not_fabricate_midpoint(self):
        output = card.render(fixture())
        self.assertIn("门槛价或区间数据未取得", output)
        self.assertNotIn('width:50.0%', output)
        self.assertIn('class="verdict gray"', output)

    def test_over_target_ratio_remains_visible_without_changing_hurdle(self):
        data = fixture()
        data.update(v_ratio=160, v_labels=["5%门槛", "现价"], pos_pct=-10)
        output = card.render(data)
        self.assertIn("160%", output)
        self.assertIn('data-ratio="160"', output)
        self.assertIn("5%门槛", output)
        self.assertNotIn('left:-10', output)
        data.update(v_ratio=-20, pos_pct=100)
        output = card.render(data)
        self.assertNotIn('width:-20', output)
        self.assertIn('left:calc(100% - 22px)', output)


class TestRealScreenshot(unittest.TestCase):
    def test_browser_requires_explicit_selection(self):
        with patch.dict(os.environ, {"CHROME_BIN": ""}), patch("subprocess.run") as launch:
            with self.assertRaisesRegex(ValueError, "CHROME_BIN"):
                card.screenshot(fixture(), "ignored.png")
            launch.assert_not_called()

    def test_browser_profile_is_disposable_and_no_system_keychain(self):
        with patch.object(card.sys, "platform", "linux"), patch("subprocess.run") as launch:
            launch.return_value = subprocess.CompletedProcess([], 1, "", "offline")
            with self.assertRaisesRegex(ValueError, "无法测量"):
                card.screenshot(fixture(), "ignored.png", chrome=sys.executable)
        argv = launch.call_args.args[0]
        self.assertIn("--use-mock-keychain", argv)
        self.assertIn("--password-store=basic", argv)
        profile = next(x.split("=", 1)[1] for x in argv if x.startswith("--user-data-dir="))
        self.assertFalse(Path(profile).exists())

    @unittest.skipUnless(os.environ.get("EAL_TEST_SKILL_BROWSER") == "1"
                         and os.environ.get("CHROME_BIN"), "optional browser integration")
    def test_long_card_height_is_measured_and_footer_inside_output(self):
        with tempfile.TemporaryDirectory(prefix='card-test-') as folder:
            folder = Path(folder)
            data = fixture()
            data['sections'][0]['metrics'] = [
                {'label': '测试指标'+str(i), 'value': '未取得', 'std': '长说明测试，非公司数据。'*10}
                for i in range(12)
            ]
            data['note'] = '长说明测试，非公司数据。'*180
            data['footer'] = 'END_OF_CARD_SENTINEL'
            src, png = folder/'input.json', folder/'output.png'
            src.write_text(json.dumps(data, ensure_ascii=False))
            proc = subprocess.run([sys.executable, '-B', str(SCRIPT), '--data', str(src), '--out', str(png), '--scale', '1'], check=False, capture_output=True, text=True, timeout=90)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            raw = png.read_bytes()
            self.assertEqual(raw[:8], b'\x89PNG\r\n\x1a\n')
            width, height = struct.unpack('>II', raw[16:24])
            self.assertEqual(width, 750)
            self.assertGreater(height, 1600, '固定高度会裁切长卡')
            audit = json.loads(proc.stdout.splitlines()[-1])
            self.assertEqual(audit['metrics_rendered'], 12)
            self.assertLessEqual(audit['footer_bottom'], audit['viewport_height'])
            self.assertEqual(audit['horizontal_overflow'], [])
            self.assertTrue(audit['footer_visible'])


if __name__ == "__main__":
    unittest.main(verbosity=2)
