"""Behavioral acceptance tests; run with python -m unittest discover -s tests -v."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "option_position.py"


def position(legs=None, **kwargs):
    return {"underlying": "DEMO", "expiry": "2030-06-30", "currency": "CNY",
            "legs": legs or [], **kwargs}


def leg(kind="call", strike=100, premium=0, quantity=1, multiplier=1, **kwargs):
    return {"type": kind, "strike": strike, "premium": premium,
            "quantity": quantity, "multiplier": multiplier, **kwargs}


class OptionPositionTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SCRIPT.exists(), "The requested position calculator is not implemented")
        spec = importlib.util.spec_from_file_location("option_position", SCRIPT)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.analyze = self.module.analyze

    def test_butterfly_extrema_and_both_break_even_points(self):
        result = self.analyze(position([
            leg(strike=90, premium=14), leg(strike=100, premium=6, quantity=-2),
            leg(strike=110, premium=1)]))
        self.assertEqual(result["max_profit"], {"unbounded": False, "amount": "7"})
        self.assertEqual(result["max_loss"], {"unbounded": False, "amount": "3"})
        self.assertEqual(result["break_even"], {"points": ["93", "107"], "intervals": []})
        self.assertEqual([s["underlying_price"] for s in result["scenarios"]], ["0", "90", "100", "110"])

    def test_uncovered_call_ratio_has_unbounded_upside_loss(self):
        result = self.analyze(position([leg(strike=90), leg(strike=100, quantity=-2)]))
        self.assertEqual(result["max_loss"], {"unbounded": True, "amount": None})
        self.assertEqual(result["max_profit"]["amount"], "10")
        self.assertEqual(result["break_even"], {"points": ["110"], "intervals": [{"from": "0", "to": "90"}]})

    def test_short_twenty_calls_require_eighty_thousand_stock_units(self):
        result = self.analyze(position([leg(quantity=-20, multiplier=10000, delta=0.4)]))
        self.assertEqual(result["delta"]["option_total"], "-80000")
        self.assertEqual(result["delta"]["target_stock_quantity"], "80000")
        self.assertEqual(result["delta"]["stock_trade_quantity"], "80000")

    def test_delta_trade_subtracts_existing_stock(self):
        result = self.analyze(position([leg(quantity=-20, multiplier=10000, delta=0.4)], stock_quantity=30000, stock_entry=100))
        self.assertEqual(result["delta"]["current_portfolio_total"], "-50000")
        self.assertEqual(result["delta"]["stock_trade_quantity"], "50000")

    def test_missing_delta_is_unknown_not_zero(self):
        result = self.analyze(position([leg()], stock_quantity=4, stock_entry=0))
        self.assertIsNone(result["delta"]["option_total"])
        self.assertIsNone(result["delta"]["stock_trade_quantity"])
        self.assertEqual(result["delta"]["missing_leg_numbers"], [1])

    def test_long_box_has_fixed_net_profit_including_premiums(self):
        result = self.analyze(position([
            leg(strike=90, premium=12), leg(strike=100, premium=4, quantity=-1),
            leg("put", strike=100, premium=5), leg("put", strike=90, premium=4, quantity=-1)]))
        self.assertEqual({s["net_pnl"] for s in result["scenarios"]}, {"1"})
        self.assertEqual({s["slope"] for s in result["segments"]}, {"0"})
        self.assertEqual(result["net_pnl_bounds"], {"minimum": "1", "maximum": "1"})
        self.assertEqual(result["max_loss"]["amount"], "0")

    def test_zero_position_is_break_even_on_entire_nonnegative_axis(self):
        result = self.analyze(position())
        self.assertEqual(result["break_even"], {"points": [], "intervals": [{"from": "0", "to": None}]})
        self.assertEqual(result["delta"]["option_total"], "0")

    def test_adjacent_zero_segments_merge_and_remove_duplicate_endpoints(self):
        result = self.analyze(position([leg(strike=90), leg(strike=90, quantity=-1), leg(strike=100, quantity=0)]))
        self.assertEqual(result["break_even"], {"points": [], "intervals": [{"from": "0", "to": None}]})

    def test_missing_delta_on_zero_quantity_leg_does_not_block_hedge(self):
        result = self.analyze(position([leg(quantity=-2, multiplier=100, delta=0.4), leg(quantity=0)]))
        self.assertEqual(result["delta"]["status"], "complete")
        self.assertEqual(result["delta"]["missing_leg_numbers"], [])
        self.assertEqual(result["delta"]["option_total"], "-80")
        self.assertEqual(result["delta"]["stock_trade_quantity"], "80")

    def test_nonzero_stock_requires_explicit_entry_price(self):
        for quantity in [-1, 1]:
            with self.subTest(quantity=quantity), self.assertRaisesRegex(ValueError, "stock_entry"):
                self.analyze(position(stock_quantity=quantity))

    def test_nonterminating_root_is_exact_fraction_and_fees_are_counted_once(self):
        result = self.analyze(position(stock_quantity=3, stock_entry=0, fees=1))
        self.assertEqual(result["break_even"]["points"], ["1/3"])
        self.assertEqual(result["max_loss"]["amount"], "1")
        self.assertEqual(result["max_profit"], {"unbounded": True, "amount": None})

    def test_fee_only_position_reports_negative_best_pnl(self):
        result = self.analyze(position(fees=2))
        self.assertEqual(result["net_pnl_bounds"], {"minimum": "-2", "maximum": "-2"})
        self.assertEqual(result["max_profit"]["amount"], "0")
        self.assertEqual(result["break_even"], {"points": [], "intervals": []})

    def test_decimal_fractional_quantity_and_negative_stock_are_supported(self):
        result = self.analyze(position([leg(premium=0.1, quantity=0.5, multiplier=10)], stock_quantity=-2, stock_entry=100))
        self.assertEqual(result["net_initial_outlay"], "-199.5")
        self.assertEqual(result["scenarios"][0]["net_pnl"], "199.5")

    def test_rejects_cross_expiry_underlying_or_currency(self):
        for key, value in [("expiry", "2030-07-31"), ("underlying", "OTHER"), ("currency", "USD")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.analyze(position([leg(**{key: value})]))

    def test_rejects_missing_multiplier_unknown_fields_and_invalid_numbers(self):
        no_multiplier = leg(); del no_multiplier["multiplier"]
        invalid = [position([no_multiplier]), position(typo=1), position([leg(typo=1)]),
                   position([leg(strike=-1)]), position([leg(premium=-1)]),
                   position([leg(multiplier=0)]), position([leg(multiplier=-1)]),
                   position(fees=-1), position(stock_entry=-1), position(stock_quantity=float("inf")),
                   position([leg(delta=float("nan"))]), position([leg(quantity=True)]),
                   position([leg(delta=-0.2)]), position([leg("put", delta=0.2)])]
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.analyze(data)

    def test_cli_writes_json_and_rejects_duplicate_or_nonfinite_input(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "input.json"; output = Path(directory) / "output.json"
            source.write_text(json.dumps(position([leg(premium=0.1)])), encoding="utf-8")
            done = subprocess.run([sys.executable, str(SCRIPT), "--input", str(source), "--output", str(output)], check=False, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            result = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(result["break_even"]["points"], ["100.1"])
            for bad in ['{"legs":[],"legs":[]}', '{"fees":NaN}']:
                source.write_text(bad, encoding="utf-8")
                failed = subprocess.run([sys.executable, str(SCRIPT), "--input", str(source)], check=False, capture_output=True, text=True)
                self.assertEqual(failed.returncode, 2)
                self.assertIn("error", json.loads(failed.stderr))


if __name__ == "__main__":
    unittest.main()
