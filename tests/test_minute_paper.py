import tempfile
import unittest
from datetime import date, datetime
from unittest.mock import patch

from optional_deps import workbench_imports

with workbench_imports():
    import minute_fixture

    from equity_agent_lab import market
    from equity_agent_lab.backtest import intraday
    from equity_agent_lab.workbench import minute_feed, minute_strategies, watch
    from equity_agent_lab.workbench import minute_paper as paper
    from equity_agent_lab.workbench.store import Conflict, Store


def clock(day, hour, minute=0, second=0):
    return datetime(2025, 1, day, hour, minute, second, tzinfo=market.SHANGHAI)


class MinutePaper(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.symbols = ["000001.SZ", "600519.SH"]
        for symbol in self.symbols:
            watch.create_watch(self.store, watch.Quick(symbol=symbol, groups=["组合"]))
        self.spec = minute_strategies._save(self.store, minute_strategies.Definition(
            name="test", version=1, interval=1, fast=2, slow=5))
        self.body = {"request_id": "one", "group": "组合", "confirmed_symbols": self.symbols, "strategy_id": self.spec["id"],
                         "cash": 1000000, "authorized": True}
        self.frames = minute_fixture.sample(self.symbols, [1])[0][1]
        self.sessions = {date(2025, 1, d) for d in (6, 7, 8)}
        for target, name, effect in (
                (market.common, "urlopen", AssertionError("offline")),
                (market, "trading_days", lambda a, b: {d for d in self.sessions if a <= d <= b}),
                (minute_feed, "load", self.frame_slice)):
            mock = patch.object(target, name, side_effect=effect)
            mock.start()
            self.addCleanup(mock.stop)

    def frame_slice(self, symbols, days, intervals, now):
        self.assertEqual(symbols, self.symbols)
        frames = [f for f in self.frames if date.fromisoformat(f["time"][:10]) in days
                  and f["time"] <= now.isoformat()]
        return {1: frames}, ["fixture"]

    def create(self, start=None, **overrides):
        return paper.create(self.store, paper.Activation(**dict(self.body, **overrides)), start or clock(6, 9))

    def test_recovery_and_daily_rechecks(self):
        row = self.create()
        key = row["id"]
        for now in (clock(6, 9, 46), clock(6, 11, 30), clock(6, 14), clock(6, 15)):
            row = paper.advance(self.store, key, now)
            self.assertFalse(row["days"])
            self.assertEqual(paper.advance(self.store, key, now), row)
            self.assertFalse(paper.due(row, now))
        self.assertGreater(row["state"]["fills"], 0)
        self.assertTrue(paper.due(row, clock(6, 15, 30)))
        closed = paper.advance(Store(self.store.root), key, clock(6, 15, 30))
        self.assertEqual(len(closed["days"]), 1)
        self.assertEqual(closed["orders"], row["orders"])
        recovered = paper.advance(Store(self.store.root), key, clock(8, 16))
        self.assertEqual([d["date"] for d in recovered["days"]], sorted(d.isoformat() for d in self.sessions))
        expected = intraday.advance(intraday.initial(self.symbols, 1000000), self.spec, self.frames)
        for field in ("state", "orders"):
            self.assertEqual(recovered[field], expected[field])
        self.assertEqual(recovered["days"][1]["opening"], closed["state"]["equity"])
        self.assertAlmostEqual(sum(d["profit"] for d in recovered["days"]), recovered["state"]["equity"] - 1000000)
        self.assertNotIn("volume_lots", str(recovered))
        self.assertEqual(paper.advance(self.store, key, clock(8, 18)), recovered)

    def test_authorization_freeze_and_isolation(self):
        with self.assertRaises(ValueError):
            self.create(authorized=False)
        with self.assertRaisesRegex(ValueError, "重复"):
            self.create(confirmed_symbols=[self.symbols[0], self.symbols[0]])
        first = self.create(confirmed_symbols=self.symbols[::-1])
        second = self.create(request_id="two", cash=300000)
        watch.create_watch(self.store, watch.Quick(symbol="600002", groups=["组合"]))
        self.assertEqual(self.create(), first)
        with self.assertRaises(Conflict):
            self.create(cash=1)
        self.assertEqual(paper.advance(self.store, first["id"], clock(6, 10))["symbols"], self.symbols)
        self.assertEqual(self.store.get("minute_paper", second["id"]), second)
        self.assertEqual(market.trading_days.call_count, 1)

    def test_zero_volume_variation_does_not_commit_partial_day(self):
        key = self.create()["id"]
        symbol = self.symbols[0]
        saved = paper.advance(self.store, key, clock(6, 14, 59))
        self.assertGreater(saved["state"]["positions"][symbol]["shares"], 0)
        bar = self.frames[239]["bars"][symbol]
        bar.update(open=12, close=12, high=12, low=12, volume_lots=0)
        with self.assertRaisesRegex(ValueError, "零成交量"):
            paper.advance(self.store, key, clock(6, 16))
        self.assertEqual(self.store.get("minute_paper", key), saved)

    def test_partial_activation_stop_and_holiday(self):
        row = self.create(clock(6, 9, 30, 1))
        key = row["id"]
        self.assertFalse(paper.due(row, clock(6, 9, 31)))
        self.assertTrue(paper.due(row, clock(6, 9, 32)))
        row = paper.advance(self.store, key, clock(6, 9, 32))
        self.assertEqual(row["state"]["positions"][self.symbols[0]]["count"], 1)
        stopped = paper.stop(self.store, key, row["rev"], clock(6, 11, 30))
        final = paper.advance(self.store, key, clock(8, 16))
        self.assertEqual(final["state"]["last_time"], clock(6, 11, 30).isoformat())
        self.assertEqual(len(final["days"]), 1)
        self.assertFalse(paper.eligible(stopped, date(2025, 1, 7)))
        self.assertFalse(paper.due(final, clock(9, 10)))
        holiday = self.create(clock(9, 9), request_id="holiday")
        done = paper.advance(self.store, holiday["id"], clock(9, 10))
        self.assertFalse(paper.due(done, clock(9, 16)))

    def test_revision_or_missing_day_preserves_last_checkpoint(self):
        row = self.create()
        key = row["id"]
        saved = paper.advance(self.store, key, clock(6, 11))
        with patch.object(minute_feed, "load", return_value=({1: self.frames[240:]}, [])), \
                self.assertRaisesRegex(ValueError, "完整"):
            paper.advance(self.store, key, clock(8, 16))
        self.frames[2]["bars"][self.symbols[0]]["volume_lots"] += 1
        with self.assertRaisesRegex(ValueError, "修订"):
            paper.advance(self.store, key, clock(7, 13))
        self.assertEqual(self.store.get("minute_paper", key), saved)

    def test_concurrent_stop_cannot_be_overwritten(self):
        row = self.create()
        def stop_then_fetch(*args):
            paper.stop(self.store, row["id"], row["rev"], clock(6, 12))
            return self.frame_slice(*args)
        with patch.object(minute_feed, "load", side_effect=stop_then_fetch), \
                self.assertRaises(Conflict):
            paper.advance(self.store, row["id"], clock(6, 10))
        self.assertIsNotNone(self.store.get("minute_paper", row["id"])["stopped_at"])
