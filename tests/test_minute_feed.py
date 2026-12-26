from datetime import datetime, date
from unittest import TestCase
from unittest.mock import patch

import minute_fixture
from equity_agent_lab.market import SHANGHAI
from equity_agent_lab.workbench import minute_feed as feed


class FeedTests(TestCase):
    def test_sample_blocks_and_gap(self):
        batches, notes = minute_fixture.sample(["600519.SH"], [1, 5, 15, 30, 60])
        self.assertIn("合成", notes[0])
        self.assertEqual([len(batches[i]) for i in (1, 5, 15, 30, 60)], [720, 144, 48, 24, 12])
        self.assertEqual([f["time"][11:16] for f in batches[60][:4]], ["10:30","11:30","14:00","15:00"])
        bar = batches[60][2]["bars"]["600519.SH"]
        self.assertEqual(bar["volume_lots"], 60000)
        self.assertEqual(bar["open"], batches[1][120]["bars"]["600519.SH"]["open"])
        batches[1][4] = batches[1][5]
        with self.assertRaises(ValueError):
            minute_fixture.aggregate(batches[1], 5)

    def test_last_close_missing_data_and_actions(self):
        now = datetime(2025, 1, 6, 16, tzinfo=SHANGHAI)
        prior = date(2025, 1, 3)
        code = "600519.SH"
        day = dict(date="2025-01-06", close=10.2)
        daily = dict(symbol=code, source="tencent", missing_dates=[], adjustment="none",
                     data=[dict(date="2025-01-03", close=10), day])
        minutes = dict(symbol=code, source="tencent", interval=60, adjustment="none", warnings=[],
                       truncated=False, missing_dates=[], data=[
                           dict(time=t.isoformat(), open=10, close=10.2, high=10.2, low=10, volume_lots=10)
                           for t in feed.bar_ends(now.date(), 60)])
        def fetch():
            return feed.load([code], {now.date()}, [60], now)
        with patch.object(feed.market, "trading_days", return_value={prior}), \
                patch.object(feed.market, "get_history", return_value=daily), \
                patch.object(feed, "get_minutes", return_value=minutes):
            self.assertEqual(fetch()[0][60][0]["bars"][code]["limit_up"], 11)
            day["cash_dividend"] = 1
            with self.assertRaisesRegex(ValueError, "公司行为"):
                fetch()
            day.update(cash_dividend=0, close=10.3)
            with self.assertRaisesRegex(ValueError, "收盘"):
                fetch()
            minutes["data"].pop()
            with self.assertRaisesRegex(ValueError, "交易日历"):
                fetch()
