"""Review historical prefixes of real M2 simulations without refreshing their ledgers."""
import tempfile
import unittest
from copy import deepcopy
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

from equity_agent_lab import market
from equity_agent_lab.providers import read_json
from equity_agent_lab.workbench import paper, store, strategies

try:
    from equity_agent_lab.workbench.retrospective_paper import options, summarize
except ModuleNotFoundError as exc:
    if exc.name not in ("fastapi", "pydantic"):
        raise
    raise unittest.SkipTest("安装项目 workbench 可选依赖后测试") from exc


SYMBOL = "600001.SH"


def clock(day, hour=16, minute=0):
    return datetime(2025, 1, day, hour, minute, tzinfo=market.SHANGHAI)


class RetrospectivePaper(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = store.Store(temp.name)
        self.history = read_json(Path(__file__).resolve().parents[1] / "tests/fixtures/backtest.json", float)
        self.history["source"] = "tencent"
        self.rows = self.history["data"]
        self.dates = [row["date"] for row in self.rows]
        self.started, self.at = clock(6, 10), clock(20)
        stamp = patch.object(store, "now", return_value=clock(6, 7).isoformat())
        self.addCleanup(stamp.stop)
        self.stamp = stamp.start()
        self.one, self.three = strategies.strategies(self.db)
        network = patch.object(market.common, "urlopen", side_effect=AssertionError("offline"))
        self.addCleanup(network.stop)
        network.start()

    def activate(self, strategy=None, at=None):
        when = at or clock(6, 8)
        self.stamp.return_value = when.isoformat()
        account = paper.activate(self.db, (strategy or self.one)["id"], SYMBOL, now=when)
        self.key = account["id"]
        return account

    def settle(self, count=10):
        sessions = {date.fromisoformat(day) for day in self.dates[:count]}
        now = datetime.combine(max(sessions), paper._CLOSE, market.SHANGHAI)
        self.stamp.return_value = now.isoformat()
        with patch.object(market, "trading_days", return_value=sessions), \
             patch.object(market, "get_history", return_value=dict(self.history, data=self.rows[:count])):
            return paper.advance(self.db, self.key, now=now)

    def summary(self, dates=None, **changes):
        args = {"key": self.key, "symbol": SYMBOL, "started": self.started, "now": self.at,
                "dates": self.dates if dates is None else dates}
        return summarize(self.db, **{**args, **changes})

    def test_cutoff_pending_and_fingerprint_are_independent_of_future_fills(self):
        self.activate()
        self.settle(2)
        pending = self.summary(self.dates[:2])
        self.assertEqual((pending["signals"], pending["filled"], pending["pending"]), (1, 0, True))
        self.settle(3)
        sale = self.summary(self.dates[:3])
        self.assertEqual((sale["signals"], sale["filled"], sale["pending"]), (2, 1, True))
        final = self.settle()
        self.assertEqual(self.summary(self.dates[:2]), pending)
        self.assertEqual(self.summary(self.dates[:3]), sale)
        self.assertEqual(self.db.get("paper", self.key), final)
        self.assertEqual(set(pending), {"id", "name", "version", "signals", "filled", "rejected",
                                       "deferred", "cancelled", "pending", "reasons", "input_sha256"})

    def test_shanghai_start_excludes_earlier_intent_and_keeps_first_close(self):
        self.activate()
        self.settle()
        after = clock(7, 15).astimezone(timezone.utc)
        with self.assertRaises(ValueError):
            self.summary(self.dates[1:3], started=after)
        result = self.summary(self.dates[2:4], started=after)
        self.assertEqual((result["signals"], result["filled"], result["pending"]), (2, 1, True))
        self.assertFalse(self.summary(self.dates[-2:])["signals"])

    def test_deferred_attempts_are_counted_separately_and_can_still_be_pending(self):
        self.activate()
        for bar in self.rows[2:4]:
            bar.update(open=10.4, close=10.4, high=10.4, low=10.4, volume_lots=0)
        self.settle()
        result = self.summary(self.dates[:4])
        self.assertEqual((result["signals"], result["deferred"], result["pending"]), (1, 2, True))
        self.assertEqual(result["reasons"], [{"status": "deferred", "reason": "零成交量", "count": 2}])
        later = self.summary(self.dates[:5])
        self.assertEqual((later["deferred"], later["filled"]), (2, 1))
        earlier_signal = self.summary(self.dates[2:4], started=clock(7))
        self.assertEqual((earlier_signal["signals"], earlier_signal["deferred"], earlier_signal["pending"]),
                         (0, 0, False))

    def test_blocked_cancel_and_price_rejection_never_count_as_fills(self):
        spec = {k: v for k, v in self.one.items() if k != "id"}
        spec.update(name="cancel-test", schema_version=2, universe={}, factors={}, risk={}, market={},
                    execution={"timing": "next_open", "on_blocked": "cancel"})
        self.activate(strategies.create_strategy(self.db, spec))
        self.rows[2].update(open=10.4, close=10.4, high=10.4, low=10.4, volume_lots=0)
        self.settle()
        result = self.summary(self.dates[:3])
        self.assertEqual((result["cancelled"], result["filled"], result["pending"]), (1, 0, False))
        self.assertEqual(result["reasons"], [{"status": "cancelled", "reason": "零成交量", "count": 1}])
        self.activate()
        self.rows[2].update(open=11.44, high=11.44, low=10.4, close=10.4, volume_lots=500)
        self.settle()
        rejected = self.summary(self.dates[:3])
        self.assertEqual((rejected["filled"], rejected["rejected"], rejected["pending"]), (0, 1, False))
        self.assertEqual(rejected["reasons"], [{"status": "rejected", "reason": "涨停", "count": 1}])

    def test_only_eligible_accounts_are_visible_and_partial_windows_fail_closed(self):
        account = self.activate()
        self.assertEqual(options(self.db, SYMBOL, self.started, self.at), [])
        self.settle(2)
        self.assertEqual(options(self.db, SYMBOL, self.started, self.at),
                         [{"id": account["id"], "name": self.one["name"], "version": 1}])
        self.assertEqual(options(self.db, SYMBOL, self.started, clock(7, 15, 29)), [])
        self.assertEqual(options(self.db, SYMBOL, clock(6, 7), self.at), [])
        self.assertEqual(options(self.db, "000001.SZ", self.started, self.at), [])
        for changes in ({"dates": self.dates[:1]}, {"started": clock(6, 7)},
                        {"symbol": "000001.SZ"}, {"now": clock(7, 15, 29)}, {"key": "0" * 64},
                        {"started": self.started.replace(tzinfo=None)}, {"now": None}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.summary(**dict({"dates": self.dates[:2]}, **changes))
        with self.assertRaises(ValueError):
            self.summary()

    def test_missing_sessions_malformed_orders_or_changed_strategy_are_rejected(self):
        self.activate()
        settled = self.settle()
        rev = settled["rev"]
        for field, value in (("curve", settled["curve"][:2] + settled["curve"][3:]),
                             ("orders", settled["orders"][1:]), ("orders", settled["orders"][::-1]),
                             ("strategy_sha256", "0" * 64), ("source", "synthetic"),
                             ("activated_at", clock(6, 11).isoformat())):
            rev = self.db.put("paper", self.key, dict(settled, **{field: value}), rev)["rev"]
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.summary()
        for field, value in (("signal_date", self.dates[0]), ("reason", "private-fixture"),
                             ("quantity", 0), ("price", None), ("symbol", "000001.SZ"), ("side", "sell")):
            changed = deepcopy(settled)
            changed["orders"][0][field] = value
            rev = self.db.put("paper", self.key, changed, rev)["rev"]
            with self.subTest(order_field=field), self.assertRaises(ValueError) as cm:
                self.summary()
            self.assertNotIn("private-fixture", str(cm.exception))
