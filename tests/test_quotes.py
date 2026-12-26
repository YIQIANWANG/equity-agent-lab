"""Synthetic snapshots and exchange sessions. No network or wall-clock dependency."""

import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch

from equity_agent_lab.market import quotes, trading
from equity_agent_lab.market.common import SHANGHAI, DataError, parse_symbol


def local(value):
    return datetime.fromisoformat(value).replace(tzinfo=SHANGHAI)


def tencent(at="2026-12-15 10:00:00", price="11", currency="CNY"):
    fields = [""] * 39
    fields[1:7] = ["甲公司", "600001", price, "10", "10.50", "100"]
    fields[30:36] = [local(at).strftime("%Y%m%d%H%M%S"), "1", "10", "12", "10", currency]
    return ('v_sh600001="' + "~".join(fields) + '";').encode("gbk")


def sina(at="2026-12-15 10:00:00", price="11"):
    fields = [""] * 33
    fields[0:6] = ["甲公司", "10.50", "10", price, "12", "10"]
    fields[8] = "10000"
    fields[30:32] = at.split()
    return ('var hq_str_sh600001="' + ",".join(fields) + '";').encode("gbk")


class SnapshotTests(unittest.TestCase):
    def request(self, first, second, now="2026-12-15 10:00:05"):
        sessions = {date(2026, 12, day) for day in (11, 14, 15)}
        with patch.object(trading, "_month", return_value=sessions), \
                patch.object(quotes, "fetch_bytes", side_effect=[first, second]):
            return quotes.quote(parse_symbol("sh600001"), now=local(now))

    def test_two_sources_and_normalized_units(self):
        result = self.request(tencent(), sina())
        self.assertEqual(result["freshness"], "recent")
        self.assertEqual(result["price_check"], "matched")
        self.assertEqual(result["age_seconds"], 5)
        self.assertEqual(result["data"]["change_pct"], 10)
        self.assertEqual(result["data"]["volume_lots"], 100)
        self.assertEqual(result["data"]["quote_time"], "2026-12-15T10:00:00+08:00")
        self.assertEqual(set(result["source_times"]), {"tencent", "sina"})
        self.assertEqual(result["warnings"], [])

    def test_stale_timestamps_are_excluded(self):
        old = "2025-12-15 10:00:00"
        result = self.request(tencent(old), sina())
        self.assertEqual(result["price_check"], "single")
        self.assertEqual(result["source"], "sina")
        self.assertEqual(result["data"]["volume_lots"], 100)
        self.assertIn("过期", result["warnings"][0])
        with self.assertRaisesRegex(DataError, "过期"):
            self.request(tencent(old), sina("2026-12-15 09:59:04"))
        with self.assertRaisesRegex(DataError, "超前"):
            self.request(tencent("2026-12-15 10:00:15"), DataError("无数据"))

    def test_breaks_and_weekends_reference_last_auction(self):
        for observed, now, stage in (
            ("2026-12-11 16:15:00", "2026-12-13 10:00:00", "closed"),
            ("2026-12-14 15:05:00", "2026-12-15 08:00:00", "pre_open"),
            ("2026-12-15 09:25:00", "2026-12-15 09:28:00", "opening_break"),
            ("2026-12-15 11:30:00", "2026-12-15 12:58:00", "lunch_break"),
            ("2026-12-15 15:05:00", "2026-12-15 18:00:00", "post_close"),
        ):
            with self.subTest(stage=stage):
                value = self.request(tencent(observed), sina(observed), now)
                self.assertEqual(value["session"], stage)
                self.assertEqual(value["freshness"], "last_session")
        with self.assertRaisesRegex(DataError, "过期"):
            self.request(tencent(), sina(), "2026-12-15 15:40:00")

    def test_pre_close_ticks_are_not_final_prices(self):
        at = "2026-12-15 14:59:05"
        with self.assertRaisesRegex(DataError, "过期"):
            self.request(tencent(at), sina(at), "2026-12-15 15:01:00")

    def test_same_time_and_large_conflicts_are_rejected(self):
        for second in (sina(price="11.01"), sina("2026-12-15 09:59:59", "11.50")):
            with self.assertRaisesRegex(DataError, "冲突"):
                self.request(tencent(), second)
        result = self.request(tencent(), sina("2026-12-15 10:00:01", "11.01"))
        self.assertEqual(result["source"], "sina")
        self.assertEqual(result["data"]["price"], 11.01)
        self.assertEqual(result["price_check"], "different_times")
        self.assertIn("不同", result["warnings"][0])

    def test_bad_payload_cannot_leak_or_override_good_source(self):
        for bad in (tencent(currency="USD"), tencent(price="10.50"),
                    tencent().replace(b"sh600001", b"sz000001"), b"PRIVATE_RESPONSE"):
            result = self.request(bad, sina())
            self.assertEqual(result["source"], "sina")
            self.assertTrue(result["warnings"])
        with self.assertRaises(DataError) as error:
            self.request(b"PRIVATE_RESPONSE", sina(price="NaN"))
        self.assertNotIn("PRIVATE_RESPONSE", str(error.exception))


class TradingCalendarTests(unittest.TestCase):
    @patch.object(trading, "fetch_json")
    def test_calendar_requires_full_month_and_known_flags(self, fetch):
        month = date(2026, 10, 1)
        rows = [{"jyrq": f"2026-10-{day:02}", "jybz": "1" if day == 9 else "0"}
                for day in range(1, 32)]
        fetch.return_value = {"data": rows}
        self.assertEqual(trading.trading_days(month, date(2026, 10, 12)), {date(2026, 10, 9)})
        for invalid in ([], rows[1:], [rows[1]] + rows[1:],
                        [dict(rows[0], jybz="unknown")] + rows[1:],
                        rows[:2] + [dict(rows[2], jybz="1")] + rows[3:]):  # Saturday
            fetch.return_value = {"data": invalid}
            with self.assertRaises(DataError):
                trading.trading_days(month, month)

    @patch.object(trading, "_month", return_value={date(2026, 12, 14), date(2026, 12, 15)})
    def test_explicit_clock_is_converted_to_shanghai_before_calendar_lookup(self, month):
        for at in ("2026-12-15 10:00:00", "2026-12-15 06:00:00"):
            now = local(at)
            with self.subTest(at=at):
                result = trading.session(now.astimezone(timezone.utc))
                self.assertEqual(result, trading.session(now))
                self.assertEqual(result[2].tzinfo, SHANGHAI)
        with self.assertRaises(DataError):
            trading.session(datetime(2026, 12, 15, 10))

    @patch.object(trading, "_month")
    def test_first_holiday_uses_previous_month(self, month):
        month.side_effect = [{date(2026, 10, 9)}, {date(2026, 9, 30)}]
        stage, reference, _ = trading.session(local("2026-10-01 10:01:00"))
        self.assertEqual(stage, "closed")
        self.assertEqual(reference, local("2026-09-30 15:00:00"))

    @patch.object(trading, "_month", return_value={date(2026, 12, 15)})
    def test_calendar_lookup_crosses_close(self, month):
        with patch.object(trading, "datetime", wraps=datetime) as clock:
            clock.now.side_effect = [local("2026-12-15 14:59:58"), local("2026-12-15 15:00:01")]
            stage, reference, _ = trading.session()
        self.assertEqual(stage, "post_close")
        self.assertEqual(reference, local("2026-12-15 15:00:00"))
