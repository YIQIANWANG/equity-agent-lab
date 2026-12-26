"""本地工具的财务校验契约；全部为虚构测试数据，不访问网络。"""
import contextlib
import io
import runpy
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FINANCIAL_PATHS = (
    ROOT / 'scripts/financial_rigor.py',
)


def quiet_call(function, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return function(*args, **kwargs)


class TestFinancialValidation(unittest.TestCase):
    def test_cross_validate_requires_comparable_evidence(self):
        cases = [
            ({'公告': -100, '数据源': -200}, False),
            ({'公告': -100, '数据源': -100}, True),
            ({'公告': 0, '数据源': 0}, True),
            ({'公告': 0, '数据源': 10}, False),
            ({'公告': -10, '数据源': 10}, False),
            ({'公告': 100, '数据源': 100.5}, True),
            ({'公告': 100, '数据源': 103}, False),
            ({'公告': 100}, False),
            ({}, False),
            ({'公告': None, '数据源': 100}, False),
            ({'公告': float('nan'), '数据源': 100}, False),
            ({'公告': float('inf'), '数据源': 100}, False),
            ({'公告': True, '数据源': 1}, False),
        ]
        for path in FINANCIAL_PATHS:
            module = runpy.run_path(str(path))
            for values, expected in cases:
                with self.subTest(copy=path.parent.parent.name, values=values):
                    actual = quiet_call(module['cross_validate'], '测试指标', values)
                    self.assertEqual(actual['all_consistent'], expected)
                    if not expected or len(set(values.values())) > 1:
                        self.assertIsNone(actual['consensus'])

    def test_cross_validate_rejects_invalid_tolerance(self):
        for path in FINANCIAL_PATHS:
            module = runpy.run_path(str(path))
            for tolerance in (-1, float('nan'), float('inf')):
                with self.subTest(copy=path.parent.parent.name, tolerance=tolerance):
                    actual = quiet_call(module['cross_validate'], '测试指标',
                                        {'公告': 100, '数据源': 100},
                                        tolerance_pct=tolerance)
                    self.assertFalse(actual['all_consistent'])

    def test_decimal_expression_avoids_float_intermediate(self):
        cases = [
            ('0.1 + 0.2', 0.3),
            ('(9007199254740993 + 1) - 9007199254740993', 1.0),
            ('1.1e2 / (2 + 3)', 22.0),
            ('-2 * (3 + 4)', -14.0),
            ('1.1 ** 2', 1.21),
            ('1 / 0', None),
            ('__import__("os")', None),
            ('1e9999', None),
        ]
        for path in FINANCIAL_PATHS:
            module = runpy.run_path(str(path))
            for expression, expected in cases:
                with self.subTest(copy=path.parent.parent.name, expression=expression):
                    self.assertEqual(quiet_call(module['exact_calc'], expression), expected)

    def test_market_cap_rejects_invalid_or_missing_values(self):
        for path in FINANCIAL_PATHS:
            module = runpy.run_path(str(path))
            for values in [(10, 100, 0), (10, -100, -1000),
                           (float('nan'), 100, 1000), (10, 100, None),
                           (10, 100, float('inf'))]:
                with self.subTest(copy=path.parent.parent.name, values=values):
                    self.assertFalse(quiet_call(module['verify_market_cap'], *values))

    def test_cli_signals_failed_validation(self):
        for path in FINANCIAL_PATHS:
            for args in [
                ['cross-validate', '--field', '测试', '--values', '{"甲":-100,"乙":-200}'],
                ['verify-market-cap', '--price', '10', '--shares', '100', '--reported', '0'],
                ['calc', '--expr', '1/0'],
            ]:
                with self.subTest(copy=path.parent.parent.name, args=args):
                    result = subprocess.run([sys.executable, '-B', str(path)] + args,
                                            check=False, capture_output=True, text=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn('Traceback', result.stderr)


if __name__ == '__main__':
    unittest.main(verbosity=2)
