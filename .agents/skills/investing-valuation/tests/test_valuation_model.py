"""Original-framework regressions (独立维护版：方法测试自原快卡线迁入、路径已适配). All numbers are synthetic offline tests."""
from pathlib import Path
from decimal import Decimal
import importlib.util
import unittest

ROOT = Path(__file__).resolve().parents[1]


def load_model():
    path = ROOT / 'scripts' / 'valuation_model.py'
    assert path.is_file(), '缺少本技能计算器脚本：无法约束 R/GG 及利率门槛'
    spec = importlib.util.spec_from_file_location('valuation_model_under_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fixture():
    return {
        'name': '离线公式测试（非真实公司）', 'code': 'OFFLINE TEST',
        'report_currency': 'HKD', 'amount_unit': '百万元',
        'quote': {'price': '10', 'market_cap': '1000', 'currency': 'HKD',
                  'asof': '2026-10-16', 'source': 'synthetic quote'},
        'profit': {'amount': '100', 'period': 'FY2025', 'source': 'synthetic profit'},
        'rf': {'pct': '3', 'asof': '2026-10-16', 'source': 'synthetic rate'},  # rf=3 → 门槛 5（中资规则 max(3.5, Rf+2)）
        'market': 'HK',
        'payout': {'committed_pct': '50', 'source': 'synthetic policy',
                   'period': 'FY2025-FY2027'},
        'tax': {'pct': '20', 'condition': '离线假设，不代表任何人税率',
                'source': 'synthetic condition'},
        'buybacks': {'years': [
            {'year': 2023, 'amount': '10', 'source': 'synthetic cancellation'},
            {'year': 2024, 'amount': '10', 'source': 'synthetic cancellation'},
            {'year': 2025, 'amount': '10', 'source': 'synthetic cancellation'}
        ]},
        'cash_base': {'amount': '100', 'basis': 'reconstructed_2y_mean',
                      'period': 'FY2024-FY2025', 'source': 'synthetic verified cash bridge',
                      'reconciled': True},
        'quality': {
            'credibility': '高', 'payout_willingness': '强', 'cyclicality': '非周期',
            'source': 'synthetic five-trap review',
            'traps': {'cash_deterioration': False, 'moat_erosion': False,
                      'industry_decline': False, 'payout_doubt': False,
                      'management_damage': False}
        }
    }


class TestOriginalFormula(unittest.TestCase):
    def test_payment_tax_and_cancellation_are_inside_core_return(self):
        result = load_model().calculate(fixture())
        # (100 * 50% * 80% + 10) / 1000 = 5%, not FCF / cap.
        self.assertEqual(Decimal(result['rough_return_pct']), Decimal('5'))
        self.assertEqual(Decimal(result['precise_return_pct']), Decimal('5'))
        self.assertEqual(Decimal(result['hurdle_pct']), Decimal('5'))
        self.assertEqual(Decimal(result['target_price']), Decimal('10'))
        self.assertEqual(result['decision']['label'], '观察或等待')
        self.assertIn('精算穿透回报率', str(result['card']['sections']))


class TestMarketHurdle(unittest.TestCase):
    def test_hk_card_explains_the_rule_actually_used(self):
        data = fixture()
        data['market'] = 'HK'
        data['rf']['pct'] = '4'
        result = load_model().calculate(data)
        self.assertEqual(Decimal(result['hurdle_pct']), Decimal('6'))
        metrics = [metric for section in result['card']['sections'] for metric in section['metrics']]
        rule = next(metric['std'] for metric in metrics if metric['label'] == '目标回报率门槛')
        self.assertIn('max(3.5%, Rf+2%)', rule)

    def test_each_market_uses_its_original_floor_and_spread(self):
        model = load_model()
        for market, rate, expected in [('CN', '1', '3.5'), ('CN', '3', '5'),
                                       ('HK', '4', '6'), ('US', '4', '7')]:
            with self.subTest(market=market, rf=rate):
                data = fixture()
                data['market'] = market
                data['rf']['pct'] = rate
                self.assertEqual(Decimal(model.calculate(data)['hurdle_pct']), Decimal(expected))

    def test_missing_rate_cannot_silently_select_the_floor(self):
        data = fixture()
        data['rf']['pct'] = None
        result = load_model().calculate(data)
        self.assertIsNone(result['hurdle_pct'])
        self.assertIsNone(result['target_price'])
        self.assertEqual(result['decision']['color'], 'gray')

    def test_unsupported_market_is_rejected(self):
        data = fixture()
        data['market'] = 'GUESS'
        with self.assertRaises(ValueError):
            load_model().calculate(data)


class TestPayoutAndCancellationAnchors(unittest.TestCase):
    def test_absent_commitment_uses_three_year_mean_of_fiscal_ratios(self):
        data = fixture()
        data['payout'] = {'years': [
            {'year': 2023, 'dividends': '30', 'profit': '100', 'source': 'synthetic FY'},
            {'year': 2024, 'dividends': '80', 'profit': '200', 'source': 'synthetic FY'},
            {'year': 2025, 'dividends': '50', 'profit': '100', 'source': 'synthetic FY'}
        ]}
        # Mean(30%, 40%, 50%) = 40%; not ratio of totals = 40% here is coincidence.
        data['payout']['years'][1]['dividends'] = '100'  # mean = 43.333..., total = 45%.
        result = load_model().calculate(data)
        self.assertAlmostEqual(Decimal(result['payout_pct']), Decimal('130')/3)
        self.assertEqual(result['payout_basis'], '近3年财年股息支付率算术均值')

    def test_unknown_cancellation_does_not_silently_become_zero(self):
        data = fixture()
        del data['buybacks']
        result = load_model().calculate(data)
        self.assertIsNone(result['buyback_average'])
        self.assertIsNone(result['precise_return_pct'])
        self.assertEqual(result['decision']['color'], 'gray')

    def test_explicit_zero_scenario_is_labelled_as_assumption(self):
        data = fixture()
        data['buybacks'] = {'assumed_zero': True, 'reason': '未确认注销，保守假设0'}
        result = load_model().calculate(data)
        self.assertEqual(Decimal(result['precise_return_pct']), Decimal('4'))
        self.assertTrue(any('假设0' in item for item in result['assumptions']))

    def test_missing_payout_year_is_not_renamed_three_year_mean(self):
        data = fixture()
        data['payout'] = {'years': [
            {'year': 2023, 'dividends': '30', 'profit': '100', 'source': 'synthetic FY'},
            {'year': 2025, 'dividends': '50', 'profit': '100', 'source': 'synthetic FY'}
        ]}
        self.assertIsNone(load_model().calculate(data)['payout_pct'])


class TestCashReconstruction(unittest.TestCase):
    def test_missing_cash_base_remains_rough_only_despite_auxiliary_fcf(self):
        data = fixture()
        del data['cash_base']
        data['auxiliary'] = {'fcf': '1000', 'pe': '8', 'pb': '0.5'}
        result = load_model().calculate(data)
        self.assertEqual(Decimal(result['rough_return_pct']), Decimal('5'))
        self.assertIsNone(result['precise_return_pct'])
        self.assertIsNone(result['target_price'])
        self.assertEqual(result['decision']['color'], 'gray')
        self.assertIn('粗算', result['card']['verdict_sub'])

    def test_unreconciled_cfo_bridge_is_not_certified_as_original_aa(self):
        data = fixture()
        data['cash_base'].update(basis='cfo_minus_capex', reconciled=False)
        result = load_model().calculate(data)
        self.assertIsNone(result['precise_return_pct'])
        self.assertIsNone(result['cash_base'])

    def test_original_receipts_expenses_and_investment_deductions_are_reconstructed(self):
        data = fixture()
        del data['cash_base']
        row = {
            'year': 2024, 'receipt_cash': '285', 'tax_refunds': '0',
            'asset_disposals': '2', 'investment_income': '3',
            'nonrecurring_in_base': '0', 'supplier_cash': '80', 'employee_cash': '50',
            'cash_taxes': '20', 'cash_interest': '10', 'cash_operating_expenses': '0',
            'capex_cash': '20', 'acquisitions_cash': '10', 'other_necessary_cash': '0',
            'delta_advances': '0',
            'reconciled': True, 'source': 'synthetic actual-receipts cash bridge'
        }
        # 285+0+2+3-80-50-20-10-0-20-10 = 100；预收无净增不调整。
        second = dict(row, year=2025, receipt_cash='305')
        data['cash_years'] = [row, second]
        result = load_model().calculate(data)
        self.assertEqual(Decimal(result['cash_base']), Decimal('110'))
        self.assertEqual(Decimal(result['precise_return_pct']), Decimal('5.4'))
        self.assertEqual(len(result['cash_reconstruction']), 2)

    def test_advance_increase_is_deducted_as_a_listed_conservative_adjustment(self):
        data = fixture()
        del data['cash_base']
        row = {
            'year': 2024, 'receipt_cash': '300', 'tax_refunds': '0',
            'asset_disposals': '2', 'investment_income': '3',
            'nonrecurring_in_base': '0', 'supplier_cash': '80', 'employee_cash': '50',
            'cash_taxes': '20', 'cash_interest': '10', 'cash_operating_expenses': '0',
            'capex_cash': '20', 'acquisitions_cash': '10', 'other_necessary_cash': '0',
            'delta_advances': '20',
            'reconciled': True, 'source': 'synthetic advance adjustment'
        }
        # 物理结余 300+2+3-190 = 115；预收净增 20 单列剔除 → 95。
        second = dict(row, year=2025, receipt_cash='310', delta_advances='0')
        data['cash_years'] = [row, second]
        result = load_model().calculate(data)
        self.assertEqual(Decimal(result['cash_base']), Decimal('110'))
        first = result['cash_reconstruction'][0]
        self.assertEqual(Decimal(first['cash_residual']), Decimal('115'))
        self.assertEqual(Decimal(first['advance_conservatism']), Decimal('-20'))
        self.assertEqual(Decimal(first['adjusted_residual']), Decimal('95'))

    def test_advance_decrease_is_not_adjusted(self):
        data = fixture()
        del data['cash_base']
        row = {
            'year': 2024, 'receipt_cash': '300', 'tax_refunds': '0',
            'asset_disposals': '2', 'investment_income': '3',
            'nonrecurring_in_base': '0', 'supplier_cash': '80', 'employee_cash': '50',
            'cash_taxes': '20', 'cash_interest': '10', 'cash_operating_expenses': '0',
            'capex_cash': '20', 'acquisitions_cash': '10', 'other_necessary_cash': '0',
            'delta_advances': '-15',
            'reconciled': True, 'source': 'synthetic advance decrease'
        }
        second = dict(row, year=2025)
        data['cash_years'] = [row, second]
        result = load_model().calculate(data)
        first = result['cash_reconstruction'][0]
        self.assertEqual(first['advance_conservatism'], '0')
        self.assertEqual(first['adjusted_residual'], first['cash_residual'])

    def test_legacy_revenue_style_rows_are_not_usable_as_actual_receipts(self):
        data = fixture()
        del data['cash_base']
        data['cash_years'] = [{
            'year': year, 'revenue': '300', 'delta_receivables': '10',
            'delta_advances': '-5', 'asset_disposals': '2', 'investment_income': '3',
            'nonrecurring_in_base': '0', 'supplier_cash': '80', 'employee_cash': '50',
            'cash_taxes': '20', 'cash_interest': '10', 'capex_cash': '20',
            'acquisitions_cash': '10', 'other_necessary_cash': '0',
            'reconciled': True, 'source': 'legacy approximate rows'
        } for year in (2024, 2025)]
        result = load_model().calculate(data)
        self.assertIsNone(result['cash_base'])
        self.assertIsNone(result['precise_return_pct'])
        self.assertTrue(any('实际收款' in warning for warning in result['warnings']))


class TestTaxAndCurrency(unittest.TestCase):
    def test_unknown_tax_shows_pre_tax_separately_without_net_decision(self):
        data = fixture()
        data['tax']['pct'] = None
        result = load_model().calculate(data)
        self.assertIsNone(result['precise_return_pct'])
        self.assertEqual(Decimal(result['precise_return_pre_tax_pct']), Decimal('6'))
        self.assertEqual(result['decision']['color'], 'gray')

    def test_quote_currency_conversion_has_explicit_direction(self):
        data = fixture()
        data['report_currency'] = 'CNY'
        data['fx'] = {'quote_to_report': '0.5', 'asof': '2026-10-16',
                      'source': 'synthetic 1 HKD = 0.5 CNY'}
        result = load_model().calculate(data)
        self.assertEqual(Decimal(result['market_cap_report']), Decimal('500'))
        self.assertEqual(Decimal(result['precise_return_pct']), Decimal('10'))
        self.assertEqual(Decimal(result['target_price']), Decimal('20'))

    def test_cross_currency_without_direction_cannot_compute(self):
        data = fixture()
        data['report_currency'] = 'CNY'
        with self.assertRaises(ValueError):
            load_model().calculate(data)


class TestOriginalDecision(unittest.TestCase):
    def test_full_quality_and_sufficient_margin_use_original_matrix(self):
        data = fixture()
        data['cash_base']['amount'] = '225'  # 10% vs 5%, not independent asset tests.
        data['auxiliary'] = {'pe': '100', 'pb': '10', 'fcf': '-1000'}
        result = load_model().calculate(data)
        self.assertEqual(result['decision']['label'], '标准仓位')
        self.assertEqual(result['decision']['color'], 'green')

    def test_missing_quality_cannot_become_green_by_numeric_yield(self):
        data = fixture()
        data['cash_base']['amount'] = '225'
        del data['quality']
        result = load_model().calculate(data)
        self.assertEqual(result['decision']['color'], 'gray')
        self.assertIn('待', result['decision']['label'])

    def test_high_trap_below_one_point_five_hurdle_is_excluded(self):
        data = fixture()
        data['cash_base']['amount'] = '150'  # 7% < 5% * 1.5.
        data['quality']['traps']['industry_decline'] = True
        data['quality']['traps']['moat_erosion'] = True
        result = load_model().calculate(data)
        self.assertEqual(result['decision']['label'], '排除')
        self.assertEqual(result['decision']['trap_risk'], '高')

    def test_strong_cycle_hurdle_adjustment_is_separate_from_base_target(self):
        data = fixture()
        data['cash_base']['amount'] = '150'  # GG=7%, baseII=5%, adjustedII=7%.
        data['quality'].update(cyclicality='强周期', cycle_position='顶部')
        result = load_model().calculate(data)
        self.assertEqual(Decimal(result['hurdle_pct']), Decimal('5'))
        self.assertEqual(Decimal(result['adjusted_hurdle_pct']), Decimal('7'))
        self.assertEqual(Decimal(result['target_price']), Decimal('14'))
        self.assertEqual(Decimal(result['adjusted_target_price']), Decimal('10'))
        self.assertEqual(result['decision']['label'], '观察或等待')

    def test_unknown_cycle_position_is_not_implicitly_middle(self):
        data = fixture()
        data['cash_base']['amount'] = '225'
        data['quality']['cyclicality'] = '强周期'
        result = load_model().calculate(data)
        self.assertEqual(result['decision']['color'], 'gray')

    def test_matrix_boundaries_and_low_credibility_are_preserved(self):
        model = load_model()
        cases = [('125', '高', '低', '50%'),  # GG=6%, gap1.0.
                 ('137.5', '高', '低', '标准仓位'),  # gap1.5 is explicit >=.
                 ('150', '中', '低', '70%'),
                 ('125', '中', '低', '观察（30%）'),
                 ('225', '低', '低', '观察或不建仓'),
                 ('75', '高', '低', '不建仓')]
        for amount, credibility, trap, label in cases:
            with self.subTest(amount=amount, credibility=credibility):
                data = fixture()
                data['cash_base']['amount'] = amount
                data['quality']['credibility'] = credibility
                self.assertEqual(model.calculate(data)['decision']['label'], label)


class TestEvidenceAndInvalidInputs(unittest.TestCase):
    def test_missing_required_sources_cannot_generate_verified_decision(self):
        for section, key in [('quote', 'source'), ('profit', 'period'),
                             ('payout', 'source'), ('tax', 'condition'), ('rf', 'asof')]:
            data = fixture()
            data[section].pop(key, None)
            with self.subTest(section=section, key=key), self.assertRaises(ValueError):
                load_model().calculate(data)

    def test_invalid_amounts_are_rejected(self):
        for value in [True, 'NaN', 'Infinity', '0', '-1']:
            data = fixture()
            data['quote']['market_cap'] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                load_model().calculate(data)

    def test_loss_cannot_create_normal_positive_payout_return(self):
        data = fixture()
        data['profit']['amount'] = '-100'
        result = load_model().calculate(data)
        self.assertIsNone(result['rough_return_pct'])
        self.assertEqual(result['decision']['color'], 'gray')

    def test_missing_one_cash_outflow_remains_unknown_not_zero(self):
        data = fixture()
        del data['cash_base']
        data['cash_years'] = [{'year': year, 'receipt_cash': '300', 'reconciled': True,
                              'source': 'incomplete synthetic record'} for year in [2024, 2025]]
        self.assertIsNone(load_model().calculate(data)['precise_return_pct'])

    def test_tax_unknown_is_visible_as_pre_tax_on_card_not_only_audit(self):
        data = fixture()
        data['tax']['pct'] = None
        result = load_model().calculate(data)
        metrics = [m for s in result['card']['sections'] for m in s['metrics']]
        self.assertTrue(any('税前' in m['label'] and m['value'] == '6.00%' for m in metrics))

    def test_model_renders_all_key_original_inputs_and_sources(self):
        data = fixture()
        result = load_model().calculate(data)
        labels = {m['label'] for s in result['card']['sections'] for m in s['metrics']}
        self.assertTrue({'股息税率（条件）', '无风险利率', '价值陷阱风险', '外推可信度'}.issubset(labels))
        self.assertIn('synthetic policy', result['card']['footer'])
        self.assertIn('synthetic condition', result['card']['footer'])

    def test_goodwill_above_thirty_percent_caps_original_position(self):
        data = fixture()
        data['cash_base']['amount'] = '225'
        data['quality']['goodwill_pct'] = '35'
        result = load_model().calculate(data)
        self.assertEqual(result['decision']['label'], '50%（商誉上限）')
        self.assertNotEqual(result['decision']['color'], 'green')


class TestNoSilentPolicyChanges(unittest.TestCase):
    def test_original_point_five_boundary_conflict_requires_judgment(self):
        data = fixture()
        data['cash_base']['amount'] = '112.5'  # original rows 0-0.5 and 0.5-1.5 overlap.
        result = load_model().calculate(data)
        self.assertEqual(result['decision']['color'], 'gray')
        self.assertIn('边界', result['decision']['label'])

    def test_weak_payout_cannot_coexist_with_no_payout_trap(self):
        data = fixture()
        data['cash_base']['amount'] = '225'
        data['quality']['payout_willingness'] = '弱'
        with self.assertRaises(ValueError):
            load_model().calculate(data)

    def test_outdated_three_year_windows_are_not_presented_as_latest(self):
        data = fixture()
        data['buybacks']['years'] = [dict(row, year=row['year']-1) for row in data['buybacks']['years']]
        result = load_model().calculate(data)
        self.assertIsNone(result['buyback_average'])
        self.assertEqual(result['decision']['color'], 'gray')

    def test_rounding_does_not_turn_below_hurdle_into_achievement(self):
        data = fixture()
        data['cash_base']['amount'] = '99.9999'
        result = load_model().calculate(data)
        self.assertLess(Decimal(result['precise_return_pct']), Decimal('5'))
        self.assertEqual(result['decision']['label'], '不建仓')
        self.assertIn('未舍入', result['card']['verdict_sub'])

    def test_negative_reconstructed_cash_is_not_a_buy_at_zero_signal(self):
        data = fixture()
        data['cash_base']['amount'] = '-200'
        result = load_model().calculate(data)
        self.assertLess(Decimal(result['precise_return_pct']), Decimal('0'))
        self.assertIsNone(result['target_price'])
        self.assertIsNone(result['card']['v_ratio'])

    def test_card_amounts_name_their_unit(self):
        data = fixture()
        data['amount_unit'] = '百万元'
        result = load_model().calculate(data)
        self.assertIn('百万元', result['card']['mktcap'])
        cash_metric = next(m for s in result['card']['sections'] for m in s['metrics']
                           if m['label'] == '可支配现金结余基准')
        self.assertIn('百万元', cash_metric['std'])


class TestRequiredUnitsAndRoughOnly(unittest.TestCase):
    def test_missing_amount_unit_does_not_produce_deliverable_card(self):
        data = fixture()
        del data['amount_unit']
        with self.assertRaises(ValueError):
            load_model().calculate(data)

    def test_rough_only_may_show_explicit_rough_hurdle_price_without_final_verdict(self):
        data = fixture()
        del data['cash_base']
        result = load_model().calculate(data)
        self.assertIsNone(result['target_price'])
        self.assertEqual(Decimal(result['rough_target_price']), Decimal('10'))
        self.assertEqual(result['decision']['color'], 'gray')
        self.assertIsNone(result['card']['v_ratio'])
        self.assertIn('粗算门槛参考价', result['card']['note'])


class TestWorkflowDocumentation(unittest.TestCase):
    def test_main_skill_routes_to_original_calculator_not_fcf_color_bands(self):
        content = (ROOT / 'SKILL.md').read_text()
        for requirement in ('scripts/valuation_model.py', 'max(3.5%, Rf + 2%)',
                            '不能用FCF收益率替代', '不再采用双视角取严'):
            self.assertIn(requirement, content)
        self.assertNotIn('默认门槛仍5%', content)

    def test_renderer_template_exposes_original_inputs(self):
        import json
        # 2026-10-17 快卡退役后，卡面模板随迁入本技能，测试直接核本地副本。
        data = json.loads((ROOT / 'templates' / 'card.json').read_text())
        labels = {m['label'] for s in data['sections'] for m in s['metrics']}
        self.assertTrue({'粗算穿透回报率', '精算穿透回报率', '目标回报率门槛',
                         '可支配现金结余基准', '股息支付率锚定'}.issubset(labels))

    def test_full_method_preserves_receipt_expense_path_instead_of_cfo_replacement(self):
        method = (ROOT / 'references' / 'methodology-11steps.md').read_text()
        self.assertIn('CFO仅作交叉核验', method)
        self.assertIn('AA_2y', method)
        self.assertIn('R(%) = [C × (M/100) × (1−Q/100) + O] / 市值 × 100', method)
        self.assertIn('GG(%) = [AA × (M/100) × (1−Q/100) + O] / 市值 × 100', method)

    def test_shared_tables_have_one_active_policy_for_both_quick_and_full(self):
        shared = (ROOT / 'references' / 'shared-tables.md').read_text()
        self.assertIn('中国企业（A股与港股上市的中资公司）max(3.5%, Rf + 2%)', shared)
        self.assertIn('原「港股 max(5%, Rf + 3%)」作废', shared)
        self.assertIn('A股 max(3.5%, Rf + 2%)', shared)
        self.assertIn('快速卡与完整精算共用', shared)
        self.assertNotIn('快速卡保留主入口的5%默认', shared)


class TestCardSemantics(unittest.TestCase):
    def test_cycle_adjustment_and_reference_price_are_explicit_on_card(self):
        data = fixture()
        data['cash_base']['amount'] = '150'
        data['quality'].update(cyclicality='强周期', cycle_position='顶部')
        result = load_model().calculate(data)
        card = result['card']
        metrics = {m['label']: m for s in card['sections'] for m in s['metrics']}
        self.assertEqual(metrics['周期修正后门槛']['value'], '7.00%')
        self.assertEqual(metrics['周期修正参考价']['value'], '10.00 HKD')
        self.assertIn('顶部', metrics['周期修正后门槛']['std'])
        self.assertIn('max(3.5%', metrics['目标回报率门槛']['std'])
        self.assertIn('现价', card['price'])
        self.assertIn('百万元', metrics['年均注销型回购']['std'])

    def test_incomplete_cash_cannot_present_high_credibility_as_complete(self):
        data = fixture()
        del data['cash_base']
        result = load_model().calculate(data)
        metric = next(m for s in result['card']['sections'] for m in s['metrics'] if m['label'] == '外推可信度')
        self.assertIn('待复核', metric['value'])

    def test_negative_cash_explains_no_positive_hurdle_price(self):
        data = fixture()
        data['cash_base']['amount'] = '-200'
        self.assertIn('无正常正门槛价', load_model().calculate(data)['card']['note'])

    def test_default_card_title_is_composite_valuation(self):
        data = fixture()
        result = load_model().calculate(data)
        self.assertEqual(result['card']['card_title'], '估值综合卡')


if __name__ == '__main__':
    unittest.main(verbosity=2)
