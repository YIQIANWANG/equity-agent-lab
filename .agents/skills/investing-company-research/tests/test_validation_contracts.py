"""本地工具的财务校验契约；全部为虚构测试数据，不访问网络。"""
import contextlib
import io
import runpy
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
FINANCIAL_PATHS = (
    ROOT / 'scripts/financial_rigor.py',
)
AUDIT_PATHS = (
    ROOT / 'scripts/report_audit.py',
)


def quiet_call(function, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return function(*args, **kwargs)


class TestSupplementalData(unittest.TestCase):
    def test_quote_fails_over_but_does_not_hide_programming_errors(self):
        fetch = runpy.run_path(str(ROOT / 'tools/ashare_data.py'))['_fetch_52w']
        good = subprocess.CompletedProcess([], 0, stdout=b'{"data":{"f174":21,"f175":11}}')
        for issue in (subprocess.TimeoutExpired("curl", 15),
                      subprocess.CompletedProcess([], 0, stdout=b'{"data":[]}'),
                      subprocess.CompletedProcess([], 1, stdout=b'')):
            with self.subTest(issue=issue), patch('subprocess.run', side_effect=[issue, good]) as run:
                self.assertEqual(fetch("600001"), (21, 11))
                self.assertEqual(run.call_count, 2)
        with patch('subprocess.run', side_effect=ConnectionError):
            self.assertEqual(fetch("600001"), ("-", "-"))
        with patch('subprocess.run', side_effect=AssertionError), self.assertRaises(AssertionError):
            fetch("600001")

    def test_optional_finmind_name_handles_unavailable_or_malformed_rows(self):
        lookup = runpy.run_path(str(ROOT / 'tools/twstock_data.py'))['_stock_name']
        responses = (ConnectionError(), io.BytesIO(b'{"status":200,"data":[null]}'),
                     io.BytesIO(b'{"status":200,"data":[{"type":"twse","stock_name":"Example"}]}'))
        with patch.dict('os.environ', clear=True), patch('urllib.request.urlopen', side_effect=responses):
            self.assertEqual(lookup('9999'), ('9999', ''))
            self.assertEqual(lookup('9999'), ('9999', ''))
            self.assertEqual(lookup('9999'), ('Example', '上市'))

    def test_optional_scan_failure_keeps_pdf_metadata(self):
        read = runpy.run_path(str(ROOT / 'scripts/pdf_read.py'))['read_meta']
        reader, scanner = Mock(), Mock()
        reader.PdfReader.return_value = Mock(is_encrypted=False, metadata={'/Title': 'Example'}, pages=[])
        scanner.open.side_effect = ValueError('invalid text layer')
        stderr = io.StringIO()
        with (patch.dict(read.__globals__, _need=Mock(side_effect=[reader, scanner])),
              contextlib.redirect_stderr(stderr)):
            report = read('fixture.pdf', None)
        self.assertEqual(report['metadata'], {'Title': 'Example'})
        self.assertEqual(report['likely_scanned_pages'], [])
        self.assertIn('scanned-page check failed', stderr.getvalue())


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


class TestReportValidation(unittest.TestCase):
    @staticmethod
    def item(**changes):
        item = {'id': 1, 'label': '测试收入', 'reported_value': 100,
                'unit': '元', 'fetched_value': 100, 'fetched_source': '公告',
                'fetched_value2': 100, 'fetched_source2': '独立数据源'}
        item.update(changes)
        return item

    def test_verdict_requires_complete_consistent_sources(self):
        cases = [
            ([self.item()], 'PASS'),
            ([], 'FAIL'),
            ([self.item(fetched_value=None)], 'FAIL'),
            ([self.item(fetched_value2=None)], 'FAIL'),
            ([self.item(fetched_source2='公告')], 'FAIL'),
            ([self.item(fetched_source='')], 'FAIL'),
            ([self.item(fetched_value2=200)], 'FAIL'),
            ([self.item(fetched_value=99.1, fetched_value2=100.9)], 'FAIL'),
            ([self.item(reported_value=None)], 'FAIL'),
            ([self.item(reported_value=float('nan'))], 'FAIL'),
            ([self.item(fetched_value=float('inf'))], 'FAIL'),
            ([self.item(fetched_value2=float('nan'))], 'FAIL'),
            ([self.item(reported_value=True)], 'FAIL'),
            ([self.item(reported_value=-100, fetched_value=-100,
                        fetched_value2=-100)], 'PASS'),
            ([self.item(reported_value=0, fetched_value=0, fetched_value2=0)], 'PASS'),
            ([self.item(reported_value=0, fetched_value=0, fetched_value2=1)], 'FAIL'),
            ([self.item(), self.item(id=2, fetched_value=None)], 'FAIL'),
        ]
        for path in AUDIT_PATHS:
            module = runpy.run_path(str(path))
            for results, expected in cases:
                with self.subTest(copy=path.parent.parent.name, results=results):
                    actual = quiet_call(module['render_verdict'], results)
                    self.assertEqual(actual['verdict'], expected)
                    self.assertGreaterEqual(actual['pass_count'], 0)
                    if expected == 'PASS':
                        self.assertEqual(actual['pass_count'], len(results))

    def test_table_keeps_zero_and_empty_column_positions(self):
        markdown = ('| 项目 | 本期 | 上期 |\n|---|---|---|\n'
                    '| 存货 | | 20 |\n| 现金 | 0 | 10 |\n'
                    '| 应收款 | 未披露 | -5 |\n\n利润：0亿元\n')
        expected = {'存货 · 上期': 20, '现金 · 本期': 0,
                    '现金 · 上期': 10, '应收款 · 上期': -5, '利润': 0}
        for path in AUDIT_PATHS:
            module = runpy.run_path(str(path))
            with self.subTest(copy=path.parent.parent.name):
                points = module['extract_data_points'](markdown)
                self.assertEqual({p['label']: p['reported_value'] for p in points}, expected)

    def test_blank_first_header_preserves_value_columns(self):
        markdown = '||本期|上期|\n|---|---|---|\n|现金|0|20|\n'
        for path in AUDIT_PATHS:
            module = runpy.run_path(str(path))
            with self.subTest(copy=path.parent.parent.name):
                points = module['extract_data_points'](markdown)
                self.assertEqual({p['label']: p['reported_value'] for p in points},
                                 {'现金 · 本期': 0, '现金 · 上期': 20})


if __name__ == '__main__':
    unittest.main(verbosity=2)
