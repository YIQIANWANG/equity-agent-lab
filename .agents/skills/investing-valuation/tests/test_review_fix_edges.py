"""Additional edge regressions for the eight reviewed defects; synthetic only (独立维护版副本)."""
from decimal import Decimal, localcontext
from fractions import Fraction
import json
import unittest

from test_valuation_model import fixture, load_model


def history():
    return [{'year': year, 'dividends': '10', 'profit': '100', 'source': 'synthetic FY'}
            for year in (2023, 2024, 2025)]


class TestAnnualRecordValidation(unittest.TestCase):
    def test_fiscal_years_are_integer_not_bool_float_or_string(self):
        for section in ('payout', 'buybacks'):
            for value in (True, 2025.0, '2025'):
                data = fixture()
                data['payout'] = {'years': history()}
                data[section]['years'][-1]['year'] = value
                with self.subTest(section=section, year=value), self.assertRaises(ValueError):
                    load_model().calculate(data)

    def test_duplicate_outside_selected_window_is_rejected(self):
        for section in ('payout', 'buybacks'):
            data = fixture()
            data['payout'] = {'years': history()}
            rows = data[section]['years']
            rows[:0] = [dict(rows[0], year=2019), dict(rows[0], year=2019)]
            with self.subTest(section=section), self.assertRaises(ValueError):
                load_model().calculate(data)

    def test_selected_policy_or_assumption_does_not_hide_duplicate_records(self):
        for section in ('payout', 'buybacks'):
            data = fixture()
            if section == 'payout':
                data['payout']['years'] = history()
            else:
                data['buybacks'].update(assumed_zero=True, reason='synthetic scenario')
            data[section]['years'].insert(0, dict(data[section]['years'][0]))
            with self.subTest(section=section), self.assertRaises(ValueError):
                load_model().calculate(data)


class TestCashPeriodAnchors(unittest.TestCase):
    def test_default_cash_base_requires_the_exact_two_year_anchor_range(self):
        for period in ('FY2025', 'latest cash bridge', 'FY2023-FY2025',
                       'FY2025-FY2024', 'FY2024-FY2026'):
            data = fixture()
            data['cash_base'].update(amount='225', period=period)
            with self.subTest(period=period):
                result = load_model().calculate(data)
                self.assertIsNone(result['cash_base'])
                self.assertEqual(result['decision']['color'], 'gray')
                self.assertTrue(result['warnings'])

    def test_cash_variants_require_explicit_range_reason_and_anchor_end(self):
        for basis in ('reconstructed_all_mean', 'reconstructed_excl_mean',
                      'reconciled_original_bridge'):
            for period, reason in (('FY2020-FY2025', None),
                                   ('FY2020-FY2031', 'synthetic variant'),
                                   ('FY2019-FY2021', 'synthetic variant'),
                                   ('full history', 'synthetic variant')):
                data = fixture()
                data['cash_base'].update(amount='225', basis=basis, period=period)
                if reason is not None:
                    data['cash_base']['reason'] = reason
                with self.subTest(basis=basis, period=period, reason=reason):
                    result = load_model().calculate(data)
                    self.assertIsNone(result['precise_return_pct'])
                    self.assertEqual(result['decision']['color'], 'gray')
                    self.assertTrue(result['warnings'])

    def test_valid_explicit_variant_remains_distinct_from_two_year_default(self):
        data = fixture()
        data['cash_base'].update(basis='reconstructed_all_mean', period='FY2020–FY2025',
                                 reason='synthetic all-period reconstruction')
        result = load_model().calculate(data)
        self.assertEqual(Decimal(result['cash_base']), Decimal('100'))
        self.assertEqual(result['cash_base_period'], 'FY2020–FY2025')

    def test_explicit_cash_variant_keeps_its_meaning_and_selection_reason_on_card(self):
        for basis, expected in (('reconstructed_all_mean', '全期均值'),
                                ('reconstructed_excl_mean', '剔除年份均值'),
                                ('reconciled_original_bridge', '原收支等价现金桥')):
            data = fixture()
            data['cash_base'].update(basis=basis, period='FY2020-FY2025',
                                     reason='synthetic deliberate cash selection')
            with self.subTest(basis=basis):
                result = load_model().calculate(data)
                visible = str(result['card'])
                self.assertIn(expected, visible)
                self.assertIn('synthetic deliberate cash selection', visible)
                self.assertEqual(result['cash_base_period'], 'FY2020-FY2025')

    def test_nonannual_profit_requires_a_valid_integer_explicit_anchor(self):
        for anchor in (None, True, 2025.0, '2025'):
            data = fixture()
            data['profit']['period'] = 'TTM2026Q2'
            if anchor is not None:
                data['anchor_year'] = anchor
            with self.subTest(anchor=anchor):
                if anchor is None:
                    result = load_model().calculate(data)
                    self.assertIsNone(result['cash_base'])
                    self.assertEqual(result['decision']['color'], 'gray')
                else:
                    with self.assertRaises(ValueError):
                        load_model().calculate(data)


class TestCommitmentPeriods(unittest.TestCase):
    def test_invalid_commitment_without_history_keeps_payout_unknown(self):
        for period in ('FY2020-FY2022', 'FY2026-FY2028', 'ongoing policy',
                       'FY2027-FY2025'):
            data = fixture()
            data['payout']['period'] = period
            with self.subTest(period=period):
                result = load_model().calculate(data)
                self.assertIsNone(result['payout_pct'])
                self.assertIsNone(result['precise_return_pct'])
                self.assertEqual(result['decision']['color'], 'gray')
                self.assertTrue(result['warnings'])

    def test_unverifiable_commitment_falls_back_to_valid_history(self):
        data = fixture()
        data['payout'].update(period='ongoing policy', committed_pct='99', years=history())
        result = load_model().calculate(data)
        self.assertEqual(Decimal(result['payout_pct']), Decimal('10'))
        self.assertEqual(result['payout_basis'], '近3年财年股息支付率算术均值')
        self.assertTrue(result['warnings'])

    def test_valid_commitment_remains_preferred_and_single_year_is_verifiable(self):
        for period in ('FY2025-FY2027', 'FY2025'):
            data = fixture()
            data['payout'].update(period=period, years=history())
            with self.subTest(period=period):
                result = load_model().calculate(data)
                self.assertEqual(Decimal(result['payout_pct']), Decimal('50'))
                self.assertEqual(result['payout_basis'], '有效承诺股息支付率')


class TestEvidenceValidation(unittest.TestCase):
    def test_fx_evidence_must_be_nonblank_strings(self):
        for key in ('source', 'asof'):
            for value in (' \n\t', True, ['not source text']):
                data = fixture()
                data['report_currency'] = 'CNY'
                data['fx'] = {'quote_to_report': '0.5', 'asof': '2026-10-16',
                              'source': 'synthetic conversion'}
                data['fx'][key] = value
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    load_model().calculate(data)

    def test_cash_row_source_cannot_be_whitespace(self):
        from test_review_boundaries import cash_rows
        data = fixture()
        del data['cash_base']
        data['cash_years'] = cash_rows(2024, 2025)
        data['cash_years'][0]['source'] = '\t \n'
        with self.assertRaises(ValueError):
            load_model().calculate(data)

    def test_explicit_zero_reason_and_cash_variant_reason_cannot_be_whitespace(self):
        data = fixture()
        data['buybacks'] = {'assumed_zero': True, 'reason': ' \t '}
        with self.assertRaises(ValueError):
            load_model().calculate(data)
        data = fixture()
        data['cash_base'].update(basis='reconstructed_all_mean', period='FY2020-FY2025',
                                 reason=' \t ')
        with self.assertRaises(ValueError):
            load_model().calculate(data)

    def test_annual_sources_are_validated_even_outside_window_or_under_policy(self):
        for section in ('payout', 'buybacks'):
            for value in ('  ', True, ['not source text']):
                data = fixture()
                if section == 'payout':
                    data['payout']['years'] = history()
                rows = data[section]['years']
                rows.insert(0, dict(rows[0], year=2020, source=value))
                with self.subTest(section=section, value=value), self.assertRaises(ValueError):
                    load_model().calculate(data)

    def test_supplied_evidence_is_checked_even_if_related_number_is_unknown(self):
        for section, key in (('tax', 'condition'), ('tax', 'source'), ('rf', 'asof'),
                             ('rf', 'source')):
            data = fixture()
            data[section]['pct'] = None
            data[section][key] = ' \t '
            with self.subTest(section=section, key=key), self.assertRaises(ValueError):
                load_model().calculate(data)

    def test_null_quality_is_unknown_not_a_crash(self):
        data = fixture()
        data['quality'] = None
        data['cash_base']['amount'] = '225'
        result = load_model().calculate(data)
        self.assertEqual(result['decision']['color'], 'gray')
        self.assertEqual(result['decision']['trap_risk'], '未知')

    def test_missing_quality_source_stays_gray(self):
        data = fixture()
        del data['quality']['source']
        data['cash_base']['amount'] = '225'
        self.assertEqual(load_model().calculate(data)['decision']['color'], 'gray')


class TestExactRationalArithmetic(unittest.TestCase):
    def test_true_neighbors_of_recurring_payout_boundaries_are_not_snapped(self):
        for center, labels in (('168.75', ('观察或等待',
                                         '原矩阵0.5百分点边界重叠，待人工裁决', '50%')),
                               ('206.25', ('50%', '标准仓位', '标准仓位'))):
            for offset, label in zip(('-0.00000000000000000001', '0',
                                      '0.00000000000000000001'), labels):
                data = fixture()
                data['payout'] = {'years': [dict(row, dividends='1', profit='3')
                                           for row in history()]}
                with localcontext() as ctx:
                    ctx.prec = 80
                    data['cash_base']['amount'] = str(Decimal(center) + Decimal(offset))
                with self.subTest(center=center, offset=offset):
                    result = load_model().calculate(data)
                    self.assertEqual(result['decision']['label'], label)
                    exact = (Fraction(data['cash_base']['amount']) / 3 * Fraction(4, 5)
                             + 10) / 10
                    audit = result['exact_values']['precise_return_pct']
                    self.assertEqual(Fraction(int(audit['numerator']),
                                              int(audit['denominator'])), exact)

    def test_decimal_context_cannot_change_finite_input_or_matrix_decision(self):
        data = fixture()
        data['cash_base']['amount'] = '137.49999999999999999999999999999999999999999999'
        exact = (Fraction(data['cash_base']['amount']) * Fraction(2, 5) + 10) / 10
        for precision in (6, 28):
            with self.subTest(precision=precision), localcontext() as ctx:
                ctx.prec = precision
                result = load_model().calculate(data)
                self.assertEqual(result['decision']['label'], '50%')
                self.assertEqual(Fraction(result['precise_return_pct']), exact)

    def test_direct_judgment_retains_decimal_argument_compatibility(self):
        model = load_model()
        quality = fixture()['quality']
        for precise, hurdle, cycle, expected in (
                ('5.5', '5', None, '原矩阵0.5百分点边界重叠，待人工裁决'),
                ('6.5', '5', None, '标准仓位'),
                ('7', '5', '顶部', '观察或等待'),
                ('6.5', '5', '底部', '标准仓位')):
            item = dict(quality)
            if cycle is not None:
                item.update(cyclicality='强周期', cycle_position=cycle)
            with self.subTest(precise=precise, cycle=cycle):
                result = model.judgment(Decimal(precise), Decimal(hurdle), item)
                self.assertEqual(result['label'], expected)

    def test_recurring_values_have_lossless_rational_audit(self):
        data = fixture()
        data['payout'] = {'years': [dict(row, dividends='1', profit='3') for row in history()]}
        result = load_model().calculate(data)
        audit = result.get('exact_values', {})
        self.assertIn('payout_pct', audit)
        self.assertEqual(Fraction(int(audit['payout_pct']['numerator']),
                                  int(audit['payout_pct']['denominator'])), Fraction(100, 3))
        self.assertEqual(Fraction(int(audit['precise_return_pct']['numerator']),
                                  int(audit['precise_return_pct']['denominator'])), Fraction(11, 3))
        json.dumps(result, allow_nan=False)


class TestDecimalInputBoundary(unittest.TestCase):
    def test_direct_float_input_is_rejected_instead_of_claimed_lossless(self):
        for value in (137.5, 0.1, float('inf'), float('nan')):
            data = fixture()
            data['cash_base']['amount'] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                load_model().calculate(data)

    def test_number_accepts_only_explicit_numeric_types(self):
        model = load_model()
        for value in (True, None, [], {}, complex(1, 2)):
            with self.subTest(value=value), self.assertRaises(ValueError):
                model.number(value, 'test value')
        for value in ('0.1', Decimal('0.1'), Fraction(1, 10)):
            with self.subTest(value=value):
                self.assertEqual(model.number(value, 'test value'), Fraction(1, 10))

    def test_decimal_input_result_is_json_serializable_without_decimal_leaks(self):
        data = fixture()
        data['quote']['price'] = Decimal('10.1234567890123456789')
        data['cash_base']['amount'] = Decimal('137.4999999999999999999999999999999')
        result = load_model().calculate(data)
        json.dumps(result, allow_nan=False)
        self.assertEqual(result['decision']['label'], '50%')


class TestFiscalDividendValidation(unittest.TestCase):
    def test_negative_dividend_anywhere_is_rejected_before_selection(self):
        for has_commitment in (False, True):
            for bad_year in (2020, 2023):
                data = fixture()
                if not has_commitment:
                    data['payout'] = {}
                data['payout']['years'] = history()
                if bad_year == 2020:
                    data['payout']['years'].insert(0, dict(history()[0], year=2020,
                                                         dividends='-1'))
                else:
                    data['payout']['years'][0]['dividends'] = '-1'
                with self.subTest(commitment=has_commitment, year=bad_year), self.assertRaises(ValueError):
                    load_model().calculate(data)

    def test_negative_dividend_is_not_hidden_after_nonpositive_profit(self):
        data = fixture()
        data['payout'] = {'years': history()}
        data['payout']['years'][0]['profit'] = '-1'
        data['payout']['years'][1]['dividends'] = '-1'
        with self.assertRaises(ValueError):
            load_model().calculate(data)


if __name__ == '__main__':
    unittest.main(verbosity=2)
