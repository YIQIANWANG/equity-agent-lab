"""Offline checks for complete Shanghai intraday bars."""
import unittest
from datetime import date, datetime
from unittest.mock import patch

from equity_agent_lab.market import minutes
from equity_agent_lab.market.common import SHANGHAI, DataError


class MinuteSourceTests(unittest.TestCase):
    def setUp(self):
        self.day = date(2025, 1, 6)
        self.now = datetime(2025, 1, 6, 15, 1, tzinfo=SHANGHAI)
        self.fetch = patch.object(minutes, "fetch_json").start()
        self.addCleanup(patch.stopall)

    def setup_rows(self, interval):
        times = [t.strftime("%Y%m%d%H%M") for t in minutes.bar_ends(self.day, interval)]
        bars = [[stamp, "10", "11", "11", "10", "5"] for stamp in times]
        if interval == 1:
            bars.insert(0, ["202501060930", 9, 9, 9, 9, 2])
        stock = {"qt": {"sh600519": ["", "", "600519"]}, f"m{interval}": bars}
        self.fetch.return_value = {"code": 0, "data": {"sh600519": stock}}
        return bars

    def load(self, interval):
        return minutes.get_minutes("600519", "2025-01-06", "2025-01-06", interval,
                                   now=self.now, sessions={self.day})

    def test_period_ends_and_auction(self):
        for size in (1, 5, 15, 30, 60):
            with self.subTest(size=size):
                self.setup_rows(size)
                r = self.load(size)
                self.assertEqual(r["symbol"], "600519.SH")
                bars = r["data"]
                self.assertEqual(len(bars), 240 // size)
                self.assertTrue(bars[-1]["time"].endswith("15:00:00+08:00"))
                self.assertTrue(bars[len(bars)//2 - 1]["time"].endswith("11:30:00+08:00"))
                self.assertGreater(bars[len(bars)//2]["time"][11:16], "13:00")
                if size == 1:
                    self.assertEqual(bars[0]["open"], 9)
                    self.assertEqual(bars[0]["volume_lots"], 7)
                self.assertTrue(r["warnings"])

    def test_incomplete_and_future_periods_excluded(self):
        self.setup_rows(5)
        self.now = self.now.replace(hour=9, minute=39)
        self.assertEqual(len(self.load(5)["data"]), 1)
        self.now = self.now.replace(minute=31)
        with self.assertRaisesRegex(DataError, "尚无完整"):
            self.load(5)

    def test_gaps_duplicates_and_non_session_rejected(self):
        for change in (lambda rows: rows.pop(3), lambda rows: rows.append(rows[-1]),
                       lambda rows: rows[2].__setitem__(0, "202501061200"),
                       lambda rows: rows.reverse(), lambda rows: rows[0].__setitem__(2, "NaN"),
                       lambda rows: rows[0].__setitem__(4, "12"),
                       lambda rows: rows[0].__setitem__(5, -1)):
            change(self.setup_rows(60))
            with self.assertRaises(DataError):
                self.load(60)
        self.setup_rows(1).pop(0)
        with self.assertRaisesRegex(DataError, "缺少"):
            self.load(1)

    def test_symbol_calendar_and_coverage(self):
        self.setup_rows(15)
        self.fetch.return_value["data"]["sh600519"]["qt"]["sh600519"][2] = "600001"
        with self.assertRaises(DataError):
            self.load(15)
        for bad in (0, True, 1.0, 7, 90):
            with self.assertRaises(DataError):
                self.load(bad)
        with self.assertRaisesRegex(DataError, "640"):
            minutes.get_minutes("600519", "2025-01-02", "2025-01-06", 1, now=self.now,
                                sessions={date(2025, 1, 2), date(2025, 1, 3), self.day})
        with self.assertRaisesRegex(DataError, "交易日历"):
            minutes.get_minutes("600519", "2025-01-02", "2025-01-06", 5, now=self.now,
                                sessions={date(2025, 1, 4)})
        self.fetch.assert_called_once()
