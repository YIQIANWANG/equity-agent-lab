"""Synthetic index observations only. No requests to CSI or the exchange."""

import unittest
from datetime import date, datetime
from unittest.mock import patch

from equity_agent_lab.market import benchmark
from equity_agent_lab.market.benchmark import BENCHMARKS, get_benchmark
from equity_agent_lab.market.common import DataError, SHANGHAI


START, END = "2025-01-06", "2025-01-08"
DAYS = {date(2025, 1, i) for i in (6, 7, 8)}


def row(stamp, close=100.5, code="000300"):
    return {"tradeDate": stamp, "indexCode": code, "close": close, "extra": "PRIVATE"}


def response(*rows):
    return {"code": "200", "success": True, "data": list(rows)}


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        network = patch("equity_agent_lab.market.common.urlopen", side_effect=AssertionError("offline"))
        network.start()
        self.addCleanup(network.stop)
        source = patch.object(benchmark, "fetch_json")
        self.fetch = source.start()
        self.addCleanup(source.stop)

    @patch.object(benchmark, "trading_days", return_value=DAYS)
    def test_explicit_index_identity_and_ordered_close_only(self, calendar):
        self.assertEqual(set(BENCHMARKS), {"000300.SH", "000905.SH", "000852.SH", "000001.SH"})
        for symbol in BENCHMARKS:
            code = symbol[:6]
            self.fetch.return_value = response(row("20250108", 102, code), row("20250106", 100, code),
                                               row("20250107", 101.25, code))
            result = get_benchmark(symbol, "2025-01-05", END)
            calendar.assert_called_with(date(2025, 1, 5), max(DAYS))
            self.assertEqual(self.fetch.call_args.kwargs["params"], {
                "indexCode": code, "startDate": "20250106", "endDate": "20250108",
            })
            self.assertEqual(result, {
                "kind": "benchmark", "symbol": symbol, "currency": "CNY", "source": "csindex",
                "timezone": "Asia/Shanghai",
                "data": [{"date": START, "close": 100}, {"date": "2025-01-07", "close": 101.25},
                         {"date": END, "close": 102}],
            })

    @patch.object(benchmark, "trading_days")
    def test_shared_calendar_and_nonoverlapping_windows(self, calendar):
        days = {date(2022, 1, 5), date(2024, 1, 4), date(2024, 1, 5)}
        self.fetch.side_effect = [response(row("20220105"), row("20240104")), response(row("20240105"))]
        out = get_benchmark("000300.SH", "2022-01-05", "2024-01-05", sessions=days)
        calendar.assert_not_called()
        self.assertEqual([r["date"] for r in out["data"]], sorted(map(str, days)))
        windows = [c.kwargs["params"] for c in self.fetch.call_args_list]
        self.assertEqual([x["startDate"] for x in windows], ["20220105", "20240105"])
        self.assertEqual([x["endDate"] for x in windows], ["20240104", "20240105"])
        self.fetch.side_effect = [response(row("20220105"), row("20240104")), DataError("连接失败")]
        with self.assertRaisesRegex(DataError, "连接失败"):
            get_benchmark("000300.SH", "2022-01-05", "2024-01-05", sessions=days)

    def test_reject_missing_endpoints_gaps_duplicates_or_non_session(self):
        a, b, c = row("20250106"), row("20250107"), row("20250108")
        for rows in ([], [a, b], [b, c], [a, c], [a, a, b, c], [a, b, c, row("20250109")]):
            self.fetch.return_value = response(*rows)
            with self.subTest(rows=rows), self.assertRaises(DataError):
                get_benchmark("000300.SH", START, END, sessions=DAYS)
        self.fetch.return_value = response(a, b, c)
        with self.assertRaisesRegex(DataError, "多出"):
            get_benchmark("000300.SH", START, END, sessions={min(DAYS), max(DAYS)})

    def test_malformed_vendor_responses_do_not_leak_fields(self):
        for data in (
            "PRIVATE", {"code": "200", "success": False, "data": [row("20250106")]},
            {"code": "503", "success": True, "data": [row("20250106")]},
            response(None), response(row("20250106", code="PRIVATE")),
            response(row("PRIVATE")), response(row("20250230")), response(row(20250106)),
            *(response(row("20250106", value)) for value in
              [True, None, "PRIVATE", 0, -1, float("inf"), float("nan")]),
        ):
            self.fetch.return_value = data
            with self.subTest(data=data), self.assertRaises(DataError) as caught:
                get_benchmark("000300.SH", START, START, sessions={min(DAYS)})
            self.assertNotIn("PRIVATE", str(caught.exception))

    def test_invalid_inputs_and_intraday_never_fetch(self):
        for symbol in ("000001", "000001.SZ", "sh000300", "000300.sh", "600519.SH", None, []):
            with self.subTest(symbol=symbol), self.assertRaises(DataError):
                get_benchmark(symbol, START, END)
        for start, end in [(END, START), ("2025-02-29", END), (START, "9999-01-01")]:
            with self.assertRaises(DataError):
                get_benchmark("000300.SH", start, end)
        for days in (set(), {START}, {date(2025, 1, 5)}, {datetime(2025, 1, 6)}):
            with self.assertRaises(DataError):
                get_benchmark("000300.SH", START, END, sessions=days)
        with patch.object(benchmark, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2025, 1, 8, 15, 29, tzinfo=SHANGHAI)
            with self.assertRaisesRegex(DataError, "尚未完成"):
                get_benchmark("000300.SH", START, END, sessions=DAYS)
        self.fetch.assert_not_called()
