"""现行估值政策：检验错币种、无来源参数和被忽略的 g 会改变真实计算。"""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import build_inputs
import precheck


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dcf = load('policy_dcf', ROOT / 'scripts/dcf_standard.py')
epv = load('policy_epv', ROOT / 'scripts/epv_standard.py')


def cost():
    return {'rf': .02, 'erp': .08, 'beta': 1., 'kd_pretax': .04,
            'tax': .25, 'we': 1., 'wd': 0., 'rf_currency': 'CNY',
            'rf_source': 'synthetic CNY rate, 2026-11-25',
            'erp_source': 'synthetic forward risk premium',
            'tax_source': 'synthetic company tax note'}


def epv_input():
    return {'company_type': 'non_financial', 'cashflow_currency': 'CNY',
            'caliber': 'enterprise',
            'history': [{'year': 2025, 'revenue': 100, 'ebit': 20}],
            'normalization': {'tax_rate': .25, 'tax_source': 'synthetic tax note',
                              'da': 10, 'maintenance_capex': 8},
            'capital_cost': cost(),
            'bridge': {'netcash': 30, 'minority': 0, 'shares': 10, 'price': 25}}


def dcf_input():
    return dict(cost(), company_type='non_financial', cashflow_currency='CNY',
                fcff0=100., netcash=30., minority=0., shares=10., price=100.,
                g=.01, g_source='synthetic mature nominal growth scenario',
                years=0, g_start=.01, matrix_waccs=[.1], matrix_gs=[0., .01])


def modern_facts():
    facts = json.loads((ROOT / 'references/catl-2026-deep-facts.json').read_text())
    # 历史数值仅用于算法回归；补入的来源标记是测试数据，不能当研究证据。
    facts['company_type'] = 'non_financial'
    facts['wacc'].update(rf_currency='CNY', rf_source='synthetic matched-currency rate',
                         erp_source='synthetic premium', tax_source='synthetic effective tax')
    facts['tax_normalization_source'] = 'synthetic normalized tax'
    facts['dcf']['g_source'] = 'historical numeric regression scenario'
    facts['epv'].update(g=.02, g_source='historical growth-adjusted regression scenario')
    facts['epv']['normalization']['tax_source'] = 'synthetic normalized tax'
    return facts


class ValuationPolicyTests(unittest.TestCase):
    def test_epv_default_is_zero_growth(self):
        result = epv.compute_all(epv_input())
        # C = 20 * .75 + 10 - 8 = 17; (17/.10 + 30)/10 = 20.
        self.assertEqual(result['g'], 0.)
        self.assertAlmostEqual(result['epv']['per'], 20.)

    def test_explicit_epv_growth_changes_actual_value(self):
        data = epv_input()
        data.update(g=.03, g_source='synthetic long-run nominal scenario')
        self.assertAlmostEqual(epv.compute_all(data)['epv']['per'], 28.014285714285716)

    def test_epv_missing_tax_is_not_silently_25_percent(self):
        data = epv_input()
        del data['normalization']['tax_rate']
        with self.assertRaisesRegex(ValueError, 'tax_rate'):
            epv.compute_all(data)

    def test_currency_mismatch_rejected_by_both_engines(self):
        for engine, data, capital in [(dcf, dcf_input(), None), (epv, epv_input(), 'capital_cost')]:
            with self.subTest(engine=engine.__name__):
                (data if capital is None else data[capital])['rf_currency'] = 'USD'
                with self.assertRaisesRegex(ValueError, '币种'):
                    engine.compute_all(data)

    def test_unused_wacc_cannot_bypass_dcf_currency_check(self):
        data = dcf_input()
        data.update(wacc=.10, currency='CNY', source='unused WACC', rf_currency='USD')
        with self.assertRaisesRegex(ValueError, '币种'):
            dcf.compute_all(data)

    def test_unused_direct_cost_cannot_bypass_epv_currency_check(self):
        for caliber, unused_key in [('enterprise', 'ke'), ('equity', 'wacc')]:
            with self.subTest(caliber=caliber):
                data = epv_input()
                data['caliber'] = caliber
                data['history'][0]['net_income'] = 20
                data['capital_cost'].update({unused_key: .10, 'currency': 'CNY',
                                             'source': 'unused direct cost', 'rf_currency': 'USD'})
                with self.assertRaisesRegex(ValueError, '币种'):
                    epv.compute_all(data)

    def test_unused_wacc_cannot_bypass_card_currency_check(self):
        facts = modern_facts()
        facts['wacc'].update(wacc=.10, currency='CNY', source='unused WACC', rf_currency='USD')
        with self.assertRaisesRegex(ValueError, '币种'):
            build_inputs.build(facts)

    def test_missing_erp_evidence_rejected(self):
        data = dcf_input()
        del data['erp_source']
        with self.assertRaisesRegex(ValueError, 'erp_source'):
            dcf.compute_all(data)

    def test_financial_company_rejected_by_engines_and_precheck(self):
        for engine, data in [(dcf, dcf_input()), (epv, epv_input())]:
            with self.subTest(engine=engine.__name__):
                data['company_type'] = 'bank'
                with self.assertRaisesRegex(ValueError, '非金融'):
                    engine.compute_all(data)
        facts = modern_facts()
        facts['company_type'] = 'insurance'
        with self.assertRaisesRegex(ValueError, '非金融'):
            precheck.evaluate(facts)

    def test_card_preserves_separate_dcf_and_epv_growth(self):
        facts = modern_facts()
        facts['dcf']['g'] = '.01'
        facts['epv'].pop('g')
        result = build_inputs.build(facts)
        self.assertEqual(result['dcf']['g'], .01)
        self.assertEqual(result['epv']['g'], 0.)
        self.assertEqual(epv.compute_all(result['epv'])['g'], 0.)

    def test_card_rejects_currency_mismatch(self):
        facts = modern_facts()
        facts['wacc']['rf_currency'] = 'USD'
        with self.assertRaisesRegex(ValueError, '币种'):
            build_inputs.build(facts)

    def test_nonzero_growth_requires_reason(self):
        data = epv_input()
        data['g'] = .02
        with self.assertRaisesRegex(ValueError, 'g_source'):
            epv.compute_all(data)

    def test_explicit_dcf_growth_is_preserved(self):
        result = dcf.compute_all(dcf_input())
        self.assertAlmostEqual(result['main']['per'], 115.22222222222223)

    def test_negative_fcff_cannot_produce_turnaround_dcf(self):
        data = dcf_input()
        data['fcff0'] = -100.
        with self.assertRaisesRegex(ValueError, 'FCFF'):
            dcf.compute_all(data)

    def test_precheck_uses_epv_growth_too(self):
        facts = modern_facts()
        facts['dcf']['g'] = '0'
        facts['epv']['g'] = '.13'
        self.assertEqual(precheck.evaluate(facts)['verdict'], 'penetration_only')

    def test_cli_epv_omitted_growth_stays_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / 'input.json', Path(tmp) / 'out.json'
            src.write_text(json.dumps(epv_input()))
            result = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/epv_standard.py'),
                                     '--data', str(src), '--out', str(out)], check=False, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(out.read_text())['g'], 0.)

    def test_cli_dcf_partial_input_does_not_inherit_another_company(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / 'input.json', Path(tmp) / 'out.json'
            data = dcf_input()
            del data['fcff0']
            src.write_text(json.dumps(data))
            result = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/dcf_standard.py'),
                                     '--data', str(src), '--out', str(out)], check=False, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(out.exists())


if __name__ == '__main__':
    unittest.main()
