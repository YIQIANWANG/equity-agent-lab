import contextlib
import io
import json
import os
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from equity_agent_lab import market
from equity_agent_lab.__main__ import main
from equity_agent_lab.market import common
from equity_agent_lab.market.common import DataError, parse_symbol


DAYS = {date(2025, 1, 6), date(2025, 1, 7), date(2025, 1, 8)}
HISTORY = "query history sz000001 --start 2025-01-06 --end 2025-01-08"


def bars():
    return {"source": "test", "adjustment": "none", "warnings": [], "data": [
        {"date": "2025-01-06", "close": 10},
        {"date": "2025-01-07", "close": 12},
        {"date": "2025-01-08", "close": 9},
    ]}


def run(arguments, stdin="", expected=0):
    out, err = io.StringIO(), io.StringIO()
    with patch("sys.argv", ["lab", *arguments.split()]), patch("sys.stdin", io.StringIO(stdin)), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = 0
        try:
            main()
        except SystemExit as error:
            code = error.code
    if code != expected:
        raise AssertionError(f"exit={code}, {err.getvalue()}")
    return out.getvalue(), err.getvalue()


class PublicQueryTests(unittest.TestCase):
    def setUp(self):
        # Unexpected network access should fail the test, including CLI argument errors.
        network = patch.object(common, "urlopen", side_effect=AssertionError("no live calls"))
        network.start()
        self.addCleanup(network.stop)

    def test_code_identity(self):
        for name in ("000001", "sz000001", "000001.SZ"):
            self.assertEqual(parse_symbol(name).canonical, "000001.SZ")
        for name in ("SH000001", "600519.SZ", "sh600519.SH", "00700.HK",
                     "usAAPL", "900001", "510300", "600001&format=x", 600519):
            with self.subTest(name=name), self.assertRaises(DataError):
                market.get_quote(name)
        with self.assertRaises(DataError):
            market.get_announcements("600001", "2025-01-01", "2025-01-02", None)

    def test_bad_periods_and_no_raw_save(self):
        for args in (
            "query history 000001 --start 2025-01-02 --end 2025-01-01",
            "query announcements 600001 --start 2025-02-29 --end 2025-03-01",
            "query financials 600001 --period 2025-06-30 --as-of 2025-06-29",
            "query financials 600001 --period 9999-03-31",
            "query quote 600001 --save",
        ):
            out, err = run(args, expected=2)
            self.assertEqual(out, "")
            self.assertNotIn("Traceback", err)

    def test_public_envelope_and_dates(self):
        for kind, args, adapter, function in (
            ("quote", "", market.quotes, "quote"),
            ("announcements", "--start 2025-01-01 --end 2025-01-31 --keyword 分红",
             market.disclosures, "announcements"),
            ("financials", "--period 2024-12-31 --as-of 2025-05-01", market.disclosures, "financials"),
        ):
            payload = {"source": "test", "data": {}, "warnings": ["partial"]}
            with patch.object(adapter, function, return_value=payload) as call:
                out, _ = run(f"query {kind} 600001 {args}")
            obj = json.loads(out)
            self.assertEqual(obj["kind"], kind)
            self.assertEqual(obj["symbol"], "600001.SH")
            self.assertEqual(obj["currency"], "CNY")
            self.assertEqual(obj["timezone"], "Asia/Shanghai")
            self.assertTrue(obj["fetched_at"].endswith("+08:00"))
            self.assertEqual(obj["warnings"], ["partial"])
            self.assertEqual(call.call_args.args[0], parse_symbol("600001"))

    @patch.object(market, "trading_days", return_value=DAYS)
    def test_history_pipes_to_summary_and_rejects_incomplete_series(self, calendar):
        with patch.object(market.history, "history", side_effect=lambda *a: bars()):
            raw, _ = run(HISTORY + " --format series")
            out, _ = run("summarize", stdin=raw)
            self.assertEqual(json.loads(out)["max_drawdown_pct"], 25)
            self.assertNotIn("closes", out)

        incomplete = bars()
        incomplete["data"].pop(1)
        with patch.object(market.history, "history", return_value=incomplete):
            payload = json.loads(run(HISTORY)[0])
            self.assertEqual(payload["missing_dates"], ["2025-01-07"])
            self.assertEqual(len(payload["data"]), 2)
            self.assertEqual(run(HISTORY + " --format series", expected=2)[0], "")

    def test_holiday_and_non_session_data(self):
        with patch.object(market, "trading_days", return_value=set()):
            self.assertIn("没有交易日", run(HISTORY, expected=2)[1])
        with patch.object(market, "trading_days", return_value={min(DAYS), max(DAYS)}), \
                patch.object(market.history, "history", return_value=bars()):
            self.assertIn("日历之外", run(HISTORY, expected=2)[1])


class TransportTests(unittest.TestCase):
    @patch.object(common, "urlopen")
    def test_no_raw_response_leaks_on_errors(self, fetch):
        with TemporaryDirectory() as temp:
            cwd = os.getcwd()
            try:
                os.chdir(temp)
                for payload in [b"", b"PRIVATE_RESPONSE", b"<html>PRIVATE_RESPONSE</html>"]:
                    fetch.return_value = io.BytesIO(payload)
                    out, err = run("query financials 600001 --period 2024-12-31", expected=2)
                    self.assertEqual(out, "")
                    self.assertNotIn("PRIVATE_RESPONSE", err)
                self.assertEqual(list(Path(temp).iterdir()), [])
            finally:
                os.chdir(cwd)

    @patch.object(common.time, "sleep")
    @patch.object(common, "urlopen")
    def test_bounded_retry_and_form(self, fetch, sleep):
        fetch.side_effect = [TimeoutError(), io.BytesIO(b'{"data":[]}')]
        self.assertEqual(common.fetch_json("https://example.org/test", form={"page": 1}), {"data": []})
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(fetch.call_args.args[0].data, b"page=1")
        sleep.assert_called_once()
        fetch.side_effect = TimeoutError("PRIVATE_RESPONSE")
        with self.assertRaises(DataError) as caught:
            common.fetch_json("https://example.org/test")
        self.assertEqual(fetch.call_count, 4)
        self.assertNotIn("PRIVATE_RESPONSE", str(caught.exception))
