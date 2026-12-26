"""Synthetic provider responses only. No calendar or network required."""

import json
import unittest
from datetime import date
from unittest.mock import patch

from equity_agent_lab.market.common import (
    DataError,
    HTTPStatusError,
    Symbol,
    parse_symbol,
)
from equity_agent_lab.market.history import history, tencent_daily

SH = parse_symbol("600519")
SZ = parse_symbol("000001")
START, END = date(2025, 1, 6), date(2025, 1, 7)
ROW = ["2025-01-06", "10", "11", "12", "9", "100.5"]


def tencent(rows, label="day", symbol=SH, currency="CNY"):
    quote = ["", "", symbol.code, currency]
    stock = {label: rows, "qt": {symbol.vendor: quote}}
    return {"code": 0, "data": {symbol.vendor: stock}}


def eastmoney(**changes):
    data = {"code": SZ.code, "market": 0, "klines": [",".join(ROW)]}
    return {"rc": 0, "data": dict(data, **changes)}


@patch("equity_agent_lab.market.history.fetch_json")
class HistoryTest(unittest.TestCase):
    def test_short_window_501_retries_same_dates_and_basis_with_smaller_limit(self, fetch):
        fetch.side_effect = [HTTPStatusError("test", 501), tencent([ROW])]
        self.assertEqual(history(SH, START, END, "none")["source"], "tencent")
        self.assertEqual([c.kwargs["params"]["param"] for c in fetch.call_args_list],
                         [f"sh600519,day,{START},{END},{n}," for n in (640, 2)])

    def test_adjustment_and_ohlcv(self, fetch):
        for mode, suffix in [("none", ""), ("forward", "qfq"), ("backward", "hfq")]:
            # Extra data can follow the volume on ex-dividend days.
            rows = [[END.isoformat(), *ROW[1:], {"event": "mock"}], ROW]
            fetch.return_value = tencent(rows, suffix + "day")
            result = history(SH, START, END, mode)
            param = fetch.call_args.kwargs["params"]["param"]
            self.assertEqual(param, f"sh600519,day,{START},{END},640,{suffix}")
            self.assertEqual(result["adjustment"], mode)
            self.assertEqual(result["adjustment_evidence"], suffix + "day")
            self.assertEqual(result["source"], "tencent")
            self.assertEqual(result["data"][0], {
                "date": START.isoformat(), "open": 10, "high": 12, "low": 9,
                "close": 11, "volume_lots": 100.5,
            })
            self.assertEqual(result["data"][1]["date"], END.isoformat())
            json.dumps(result, allow_nan=False)

    def test_long_ranges_and_empty_window(self, fetch):
        first = ["2022-01-04", *ROW[1:]]
        start = date.fromisoformat(first[0])
        fetch.side_effect = [tencent([first]), tencent([ROW])]
        bars = history(SH, start, END, "none")["data"]
        self.assertEqual([r["date"] for r in bars], [first[0], ROW[0]])
        windows = [c.kwargs["params"]["param"].split(",")[2:4] for c in fetch.call_args_list]
        self.assertEqual((windows[0][0], windows[1][1]), (first[0], str(END)))
        gap = date.fromisoformat(windows[1][0]) - date.fromisoformat(windows[0][1])
        self.assertEqual(gap.days, 1)
        fetch.side_effect = [tencent([first]), tencent([])]
        with self.assertRaisesRegex(DataError, "为空"):
            history(SH, start, END, "none")

    def test_unlabelled_day_is_never_used_as_adjusted(self, fetch):
        for mode, fqt in [("forward", 1), ("backward", 2)]:
            fetch.side_effect = [tencent([[*ROW[:5], "1"]], symbol=SZ), eastmoney()]
            result = history(SZ, START, END, mode)
            self.assertEqual(result["source"], "eastmoney")
            self.assertEqual(fetch.call_args.kwargs["params"]["secid"], "0.000001")
            self.assertEqual(fetch.call_args.kwargs["params"]["fqt"], fqt)
            self.assertEqual(result["data"][0]["volume_lots"], 100.5)
            self.assertIn("按请求参数", result["warnings"][0])
            self.assertEqual(result["adjustment_evidence"], f"fqt={fqt}")
        fetch.side_effect = [tencent([ROW], symbol=SZ), DataError("网络异常")]
        with self.assertRaisesRegex(DataError, "day.*网络异常"):
            history(SZ, START, END, "forward")

    def test_transport_failure_restarts_whole_range(self, fetch):
        start = date(2022, 1, 4)
        first = [str(start), *ROW[1:]]
        fetch.side_effect = [
            tencent([first]), DataError("连接失败"),
            eastmoney(code=SH.code, market=1, klines=[",".join(first), ",".join(ROW)]),
        ]
        result = history(SH, start, END, "none")
        params = fetch.call_args.kwargs["params"]
        self.assertEqual((params["beg"], params["end"], params["fqt"]), ("20220104", "20250107", 0))
        self.assertEqual(result["source"], "eastmoney")
        self.assertEqual(len(result["data"]), 2)

    def test_reject_invalid_bars_without_hiding_errors(self, fetch):
        for rows in ([], [ROW, ROW], [ROW[:5]], [["2025-01-08", *ROW[1:]]],
                     [["2025-01-05", *ROW[1:]]], [["PRIVATE_RESPONSE", *ROW[1:]]]):
            fetch.return_value = tencent(rows)
            with self.assertRaises(DataError) as exc:
                history(SH, date(2025, 1, 3), END, "none")
            self.assertNotIn("PRIVATE_RESPONSE", str(exc.exception))
        for field, value in [(1, -1), (1, "NaN"), (2, "inf"), (2, None),
                             (2, "13"), (3, 8), (4, 0), (5, -1), (5, True)]:
            row = ROW.copy()
            row[field] = value
            fetch.return_value = tencent([row])
            with self.assertRaises(DataError):
                history(SH, START, END, "none")

    def test_identity_currency_and_basis_conflicts(self, fetch):
        for response in [tencent([ROW], "hfqday"), tencent([ROW], "qfqday", SZ),
                         tencent([ROW], "qfqday", currency="USD")]:
            fetch.return_value = response
            with self.assertRaises(DataError):
                history(SH, START, END, "forward")
        self.assertEqual(fetch.call_count, 3)
        for field in [{"market": 1}, {"code": SH.code}, {"currency": "HKD"}, {"fqt": 0}]:
            fetch.side_effect = [DataError("连接失败"), eastmoney(**field)]
            with self.assertRaises(DataError):
                history(SZ, START, END, "backward")

    def test_validate_inputs_before_fetch(self, fetch):
        with self.assertRaises(DataError):
            history(SH, END, START, "none")
        with self.assertRaises(DataError):
            history(SH, START, END, "qfq")
        index = Symbol("000001", "SH")
        with self.assertRaises(DataError):
            history(index, START, END, "none")
        fetch.assert_not_called()
        fetch.return_value = tencent([ROW], symbol=index)
        self.assertEqual(len(tencent_daily(index, START, END)), 1)
