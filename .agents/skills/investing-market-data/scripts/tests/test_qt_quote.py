"""Synthetic regression cases for the observed Tencent field layouts.

Network is mocked; financial field relationships and CLI output are tested.
"""
import contextlib
import importlib.util
import io
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "qt_quote.py"
spec = importlib.util.spec_from_file_location("qt_quote", SCRIPT)
quote = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quote)

def sample(symbol, time, cap, share_field, anchor=30):
    fields = [""] * (anchor + share_field + 1)
    fields[1] = "示例"
    fields[3:6] = ["4.43", "4.42", "4.42"]
    fields[anchor:anchor + 5] = [time, "0.01", "0.23", "4.46", "4.40"]
    fields[anchor + 15:anchor + 17] = [cap, "1.25"]
    fields[anchor + share_field] = str(round(float(cap) * 1e8 / 4.43))
    return 'v_' + symbol + '="' + "~".join(fields) + '";'


LINES = {
    "sz000725": sample("sz000725", "20261125160430", "1632.61", 43),
    "sz200725": sample("sz200725", "20261125160430", "1592.07", 44),
    "hk00700": sample("hk00700", "2026/11/25 15:49:35", "30624.0278", 39),
    "usAAPL": sample("usAAPL", "2026-11-24 16:00:02", "51454.09681", 32, 29),
}


class QuoteRegressionTests(unittest.TestCase):
    def cli(self, symbol, raw=None):
        output = io.StringIO()
        with patch("sys.argv", [str(SCRIPT), symbol]), patch(
            "urllib.request.urlopen", return_value=io.BytesIO((raw or LINES[symbol]).encode("gbk"))
        ), contextlib.redirect_stdout(output):
            quote.main()
        return output.getvalue()

    def test_a_share_timestamp_and_change(self):
        output = self.cli("sz000725")
        self.assertIn("quote time  : 20261125160430", output)
        self.assertIn("change 0.01 (0.23%)", output)

    def test_a_share_market_cap_pb_and_no_fake_dividend(self):
        output = self.cli("sz000725")
        self.assertIn("1632.61 亿CNY", output)
        self.assertIn("PB          : 1.25", output)
        self.assertNotIn("div yield", output)
        self.assertNotIn("52w", output)

    def test_b_share_currency(self):
        self.assertIn("1592.07 亿HKD", self.cli("sz200725"))

    def test_hk_layout(self):
        output = self.cli("hk00700")
        self.assertIn("quote time  : 2026/11/25 15:49:35", output)
        self.assertIn("30624.0278 亿HKD", output)
        self.assertNotIn("TENCENT%", output)

    def test_us_shorter_layout_and_cap_unit(self):
        output = self.cli("usAAPL")
        self.assertIn("quote time  : 2026-11-24 16:00:02", output)
        self.assertIn("51454.09681 亿USD", output)

    def test_bad_timestamp_is_rejected(self):
        with self.assertRaises(ValueError):
            self.cli("sz000725", LINES["sz000725"].replace("20261125160430", "unknown"))

    def test_inconsistent_price_change_is_rejected(self):
        with self.assertRaises(ValueError):
            self.cli("sz000725", LINES["sz000725"].replace("~4.43~4.42~", "~8.43~4.42~"))

    def test_unknown_response_is_rejected(self):
        with self.assertRaises(ValueError):
            self.cli("sz000725", 'v_pv_none_match="1";')

    def test_unverified_capitalization_is_not_published(self):
        raw = LINES["sz000725"].replace("~1632.61~", "~16326.1~")
        parsed = quote.parse_quote(raw)
        self.assertIsNone(parsed["market_cap_100m"])
        self.assertFalse(parsed["market_cap_verified"])
        self.assertNotIn("16326.1", self.cli("sz000725", raw))


if __name__ == "__main__":
    unittest.main()
