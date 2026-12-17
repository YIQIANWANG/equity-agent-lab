"""Independent review regressions (独立维护版：方法测试自原快卡线迁入). All evidence/amounts are synthetic."""
from pathlib import Path
from copy import deepcopy
from decimal import Decimal
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest

from test_valuation_model import fixture, load_model

ROOT = Path(__file__).resolve().parents[1]


def cash_rows(start, finish):
    row = {key: '0' for key in (
        'tax_refunds', 'asset_disposals', 'investment_income',
        'nonrecurring_in_base', 'supplier_cash', 'employee_cash', 'cash_taxes',
        'cash_interest', 'cash_operating_expenses', 'capex_cash',
        'acquisitions_cash', 'other_necessary_cash', 'delta_advances')}
    row.update(receipt_cash='225', reconciled=True, source='synthetic cash review')
    return [dict(row, year=year) for year in (start, finish)]


class TestReviewBoundaries(unittest.TestCase):
    def test_nonpositive_aa_cannot_be_masked_by_buybacks_into_green(self):
        for value in ('-1', '0'):
            data = fixture()
            data['cash_base']['amount'] = value
            for row in data['buybacks']['years']:
                row['amount'] = '100'
            with self.subTest(aa=value):
                result = load_model().calculate(data)
                self.assertGreater(Decimal(result['precise_return_pct']), Decimal('5'),
                                   '保留原公式算术底稿，不能用改公式修复误绿')
                self.assertEqual(result['decision']['color'], 'gray')
                self.assertIsNone(result['target_price'])
                self.assertIsNone(result['adjusted_target_price'])
                self.assertIsNone(result['card']['v_ratio'])
                self.assertTrue(result['warnings'])

    def test_conflicting_duplicate_years_are_rejected_before_windowing(self):
        for section in ('buybacks', 'payout'):
            for reverse_duplicates in (False, True):
                data = fixture()
                rows = ([{'year': year, 'amount': amount, 'source': 'synthetic cancellation'}
                         for year, amount in [(2023, '0'), (2023, '210'), (2024, '0'), (2025, '0')]]
                        if section == 'buybacks' else
                        [{'year': year, 'dividends': amount, 'profit': '100', 'source': 'synthetic dividend'}
                         for year, amount in [(2023, '0'), (2023, '210'), (2024, '0'), (2025, '0')]])
                if reverse_duplicates:
                    rows[0], rows[1] = rows[1], rows[0]
                data[section] = {'years': rows}
                with self.subTest(section=section, reverse=reverse_duplicates), self.assertRaises(ValueError):
                    load_model().calculate(data)

    def test_stale_or_future_aa_does_not_qualify_as_latest_cash_base(self):
        for mode in ('cash_base', 'cash_years'):
            for start, finish in ((2020, 2021), (2030, 2031)):
                data = fixture()
                if mode == 'cash_base':
                    data['cash_base'].update(amount='225', period=f'FY{start}-FY{finish}')
                else:
                    del data['cash_base']
                    data['cash_years'] = cash_rows(start, finish)
                with self.subTest(mode=mode, years=(start, finish)):
                    result = load_model().calculate(data)
                    self.assertIsNone(result['cash_base'])
                    self.assertIsNone(result['precise_return_pct'])
                    self.assertEqual(result['decision']['color'], 'gray')
                    self.assertIsNone(result['target_price'])
                    self.assertTrue(result['warnings'])

    def test_expired_commitment_does_not_override_valid_recent_history(self):
        data = fixture()
        data['payout'].update(committed_pct='100', period='FY2020-FY2022', years=[
            {'year': year, 'dividends': '10', 'profit': '100', 'source': 'synthetic FY'}
            for year in (2023, 2024, 2025)])
        result = load_model().calculate(data)
        self.assertEqual(Decimal(result['payout_pct']), Decimal('10'))
        self.assertEqual(Decimal(result['precise_return_pct']), Decimal('1.8'))
        self.assertNotEqual(result['decision']['color'], 'green')
        self.assertTrue(result['warnings'])

    def test_blank_evidence_is_not_accepted_as_nonempty_evidence(self):
        for section, key in (('cash_base', 'source'), ('cash_base', 'period'),
                             ('quality', 'source'), ('payout', 'source'), ('payout', 'period'),
                             ('tax', 'condition'), ('tax', 'source'), ('rf', 'asof'),
                             ('rf', 'source'), ('quote', 'asof')):
            data = fixture()
            data['cash_base']['amount'] = '225'
            data[section][key] = ' \t\n '
            with self.subTest(section=section, key=key), self.assertRaises(ValueError):
                load_model().calculate(data)

    def test_recurring_payout_ratios_do_not_shift_exact_matrix_boundaries(self):
        for amount, expected in [('168.75', 'gray'), ('206.25', 'green')]:
            data = fixture()
            data['payout'] = {'years': [
                {'year': year, 'dividends': '1', 'profit': '3', 'source': 'synthetic FY'}
                for year in (2023, 2024, 2025)]}
            data['cash_base']['amount'] = amount
            with self.subTest(amount=amount):
                result = load_model().calculate(data)
                self.assertEqual(result['decision']['color'], expected)
                self.assertEqual(Decimal(result['precise_return_pct']),
                                 Decimal('5.5' if amount == '168.75' else '6.5'))

    def test_cli_json_decimal_number_matches_identical_string_value(self):
        data = fixture()
        value = '137.49999999999999999'
        data['cash_base']['amount'] = value
        expected = load_model().calculate(data)
        raw = json.dumps(data).replace('"amount": "'+value+'"', '"amount": '+value)
        self.assertIn('"amount": '+value, raw)
        with tempfile.TemporaryDirectory(prefix='review-decimal-') as folder:
            folder = Path(folder)
            src, out, card = folder/'facts.json', folder/'result.json', folder/'card.json'
            src.write_text(raw, encoding='utf-8')
            proc = subprocess.run([sys.executable, '-B', str(ROOT/'scripts/valuation_model.py'),
                                   '--data', str(src), '--out', str(out), '--card-out', str(card)],
                                  text=True, capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            actual = json.loads(out.read_text())
            self.assertEqual(actual['precise_return_pct'], expected['precise_return_pct'])
            self.assertEqual(actual['decision']['label'], expected['decision']['label'])
            self.assertEqual(actual['decision']['color'], 'yellow')

    def test_negative_fiscal_dividend_is_rejected_before_averaging(self):
        data = fixture()
        data['cash_base']['amount'] = '225'
        data['payout'] = {'years': [
            {'year': year, 'dividends': value, 'profit': '100', 'source': 'synthetic FY'}
            for year, value in zip((2023, 2024, 2025), ('-50', '100', '100'))]}
        with self.assertRaises(ValueError):
            load_model().calculate(data)


if __name__ == '__main__':
    unittest.main(verbosity=2)
