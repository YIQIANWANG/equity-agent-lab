"""Offline settlement checks against a synthetic M2 market and Shanghai clock."""
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from equity_agent_lab import market
from equity_agent_lab.backtest import run_backtest
from equity_agent_lab.backtest.data import fingerprint
from equity_agent_lab.workbench.paper import activate, advance
from equity_agent_lab.workbench.store import Conflict, Store
from equity_agent_lab.workbench.strategies import strategies

ROOT = Path(__file__).resolve().parents[1]


def clock(day, hour=16, minute=0):
    return datetime(2025, 1, day, hour, minute, tzinfo=market.SHANGHAI)


class PaperTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.one, self.three = strategies(self.store)
        self.data = json.loads((ROOT / "tests/fixtures/backtest.json").read_text(encoding="utf-8"))
        self.data["source"] = "tencent"
        self.sessions = {date.fromisoformat(d["date"]) for d in self.data["data"]}
        self.calendar = self.mock(market, "trading_days",
                                  lambda a, b: {d for d in self.sessions if a <= d <= b})
        self.history = self.mock(market, "get_history", self.fetch)
        self.mock(market.common, "urlopen", AssertionError("offline"))

    def mock(self, target, attr, effect):
        patched = patch.object(target, attr, side_effect=effect)
        self.addCleanup(patched.stop)
        return patched.start()

    def fetch(self, code, start, end, *, sessions):
        self.assertEqual(code, "600001.SH")
        self.assertEqual(end, max(sessions).isoformat())
        return {**self.data, "start": start, "end": end,
                "data": [row for row in self.data["data"] if start <= row["date"] <= end]}

    def open_account(self, now=None):
        return activate(self.store, self.one["id"], "sh600001", now=now or clock(6, 10))

    def test_hidden_sample_cannot_reserve_a_live_account_key(self):
        key = fingerprint(["paper", self.one["id"], "600001.SH"])
        old = self.store.put("paper", key, {"source": "synthetic", "symbol": "600001.SH",
                                            "strategy_id": self.one["id"], "cash": 13})
        self.assertIsNone(self.store.find("paper", key))
        with self.store.atomic(dry_run=True) as tx:
            activate(tx, self.one["id"], "600001", now=clock(6, 10))
        self.assertEqual(self.store.all("paper"), [])

        gate = Barrier(4)

        def register(_):
            gate.wait(timeout=5)
            try:
                return self.open_account()
            except Conflict:
                return None

        with ThreadPoolExecutor(4) as workers:
            winner, = filter(None, workers.map(register, range(4)))
        self.assertEqual(self.store.all("paper"), [winner])
        self.assertEqual((winner["id"], winner["rev"], winner["cash"]), (key, 1, self.one["initial_cash"]))
        with self.assertRaises(Conflict):
            self.open_account()
        with self.store.connection() as conn:
            saved, = conn.execute("SELECT body FROM records WHERE kind='legacy-sample:paper' AND id=?", (key,))
        self.assertEqual(json.loads(saved[0]), old)

    def test_failed_replacement_preserves_sample_inside_a_caught_transaction(self):
        key = fingerprint(["paper", self.one["id"], "600001.SH"])
        old = self.store.put("paper", key, {"source": "synthetic"})
        with self.store.atomic() as tx:
            # Fail only the second insert, after the hidden account was moved.
            with tx.connection() as conn:
                conn.execute("""CREATE TEMP TRIGGER refuse BEFORE INSERT ON records
                    WHEN NEW.kind='paper' AND EXISTS(
                        SELECT 1 FROM records WHERE kind='legacy-sample:paper' AND id=NEW.id)
                    BEGIN SELECT RAISE(IGNORE); END""")
            with self.assertRaises(Conflict):
                activate(tx, self.one["id"], "600001", now=clock(6, 10))
        with self.store.connection() as conn:
            row, = conn.execute("SELECT kind,body FROM records WHERE id=?", (key,))
        self.assertEqual((row[0], json.loads(row[1])), ("paper", old))

    def test_archive_slot_and_unrelated_hidden_rows_are_never_overwritten(self):
        key = fingerprint(["paper", self.one["id"], "600001.SH"])
        sample = {"source": "synthetic"}
        self.store.put("paper", key, sample)
        self.store.put("legacy-sample:paper", key, dict(sample, cash=9))
        self.store.put("lab", key, {"preview": {"config": {"source": "sample"}}})
        self.store.put("pool_links", key, {"kind": "lab", "synthetic": True, "entry_id": "a", "target_id": "b"})
        with self.store.connection() as conn:
            rows = conn.execute("SELECT * FROM records WHERE id=? ORDER BY kind", (key,)).fetchall()
        with self.assertRaises(Conflict):
            self.open_account()
        with self.assertRaises(Conflict):
            self.store.put("lab", key, {"preview": {"config": {"source": "online"}}})
        with self.assertRaises(Conflict):
            self.store.put("pool_links", key, {"kind": "lab", "synthetic": False, "entry_id": "a", "target_id": "b"})
        with self.store.connection() as conn:
            self.assertEqual(conn.execute("SELECT * FROM records WHERE id=? ORDER BY kind", (key,)).fetchall(), rows)

    def test_registration_uses_the_shanghai_cutoff_and_a_unique_canonical_symbol(self):
        account = self.open_account(clock(6, 15, 29).astimezone(timezone.utc))
        self.assertEqual((account["symbol"], account["start"], account["as_of"]),
                         ("600001.SH", "2025-01-06", None))
        self.assertEqual(advance(self.store, account["id"], now=clock(6, 15, 29)), account)
        with self.assertRaises(Conflict):
            activate(self.store, self.one["id"], "600001.SH", now=clock(7))
        later = activate(self.store, self.three["id"], "600001", now=clock(6, 15, 30))
        self.assertEqual(later["start"], "2025-01-07")
        self.assertEqual(advance(self.store, later["id"], now=clock(7, 15, 29)), later)
        self.calendar.assert_not_called()
        self.history.assert_not_called()
        first = advance(self.store, later["id"], now=clock(7, 15, 30))
        self.assertEqual([p["date"] for p in first["curve"]], ["2025-01-07"])

    def test_first_day_signals_next_session_execution_and_unchanged_retries(self):
        key = self.open_account()["id"]
        first = advance(self.store, key, now=clock(6, 15, 30))
        self.assertEqual(first["curve"], [{"date": "2025-01-06", "nav": 1, "cash": 10000,
                                           "equity": 10000, "shares": 0, "signal": None}])
        self.assertEqual(advance(self.store, key, now=clock(7, 15, 29)), first)
        second = advance(self.store, key, now=clock(7))
        self.assertEqual(second["pending"], {"signal_date": "2025-01-07", "side": "buy"})
        self.assertEqual(second["orders"], [])
        third = advance(self.store, key, now=clock(8))
        self.assertEqual(third["orders"][0]["date"], "2025-01-08")
        self.assertEqual(third["orders"][0]["symbol"], "600001.SH")
        self.assertGreater(third["shares"], 0)
        self.assertEqual(advance(Store(self.store.root), key, now=clock(8)), third)
        sale = advance(self.store, key, now=clock(9))
        self.assertEqual((sale["shares"], sale["orders"][1]["side"]), (0, "sell"))
        self.assertEqual(sale["rev"], 5)

    def test_catch_up_matches_m2_without_persisting_market_rows(self):
        key = self.open_account()["id"]
        advance(self.store, key, now=clock(6))
        settled = advance(self.store, key, now=clock(17))
        self.assertEqual(settled["rev"], 3)
        reference = run_backtest({k: v for k, v in self.one.items() if k != "id"}, self.data)
        self.assertEqual(settled["input_sha256"], reference["input_sha256"])
        self.assertEqual(settled["orders"], [{"symbol": "600001.SH", **o} for o in reference["orders"]])
        self.assertEqual(settled["return_pct"], reference["metrics"]["return_pct"])
        self.assertEqual(settled["equity"], reference["metrics"]["final_equity"])
        self.assertEqual([p["equity"] for p in settled["curve"]],
                         [p["equity"] for p in reference["equity_curve"]])
        for field in ("open", "high", "low", "close", "volume_lots", "data"):
            self.assertNotIn('"' + field + '"', json.dumps(self.store.get("paper", key)))

    def test_weekend_clock_rollback_and_invalid_calendar(self):
        account = self.open_account(clock(10))
        key = account["id"]
        self.assertEqual(advance(self.store, key, now=clock(12)), account)
        self.history.assert_not_called()
        settled = advance(self.store, key, now=clock(13))
        self.assertEqual(settled["as_of"], "2025-01-13")
        for earlier in (clock(9), clock(13, 15, 29)):
            with self.assertRaises(Conflict):
                advance(self.store, key, now=earlier)
        self.sessions.remove(date(2025, 1, 13))
        with self.assertRaises(Conflict):
            advance(self.store, key, now=clock(14))
        self.calendar.side_effect = lambda a, b: {b, date(2025, 1, 17)}
        with self.assertRaises(ValueError):
            advance(self.store, key, now=clock(14))
        self.assertEqual(self.store.get("paper", key), settled)

    def test_revision_even_to_untraded_high_blocks_replay_and_catch_up(self):
        key = self.open_account()["id"]
        original = advance(self.store, key, now=clock(6))
        self.data["data"][0]["high"] = 10.80
        for day in (6, 8):
            with self.assertRaisesRegex(Conflict, "修订"):
                advance(self.store, key, now=clock(day))
        self.assertEqual(self.store.get("paper", key), original)

    def test_empty_missing_or_invalid_input_never_partially_settles(self):
        original = self.open_account()
        key = original["id"]
        for changes in ({"source": "synthetic"}, {"data": []}, {"missing_dates": ["2025-01-07"]},
                        {"data": self.data["data"][:1] + self.data["data"][2:]},
                        {"adjustment": "forward"}, {"symbol": "600002.SH"}):
            with self.subTest(fields=list(changes)), patch.dict(self.data, changes):
                with self.assertRaises(ValueError):
                    advance(self.store, key, now=clock(8))
                self.assertEqual(self.store.get("paper", key), original)
        self.data["data"][0].update(volume_lots=0, high=10.6, low=10.6)
        self.assertEqual(advance(self.store, key, now=clock(6))["cash"], 10000)

    def test_fallback_and_inconsistent_ledger_never_publish(self):
        key = activate(self.store, self.three["id"], "600001.SH", now=clock(6, 8))["id"]
        with patch.dict(self.data, source="eastmoney"), \
                self.assertRaisesRegex(ValueError, "缺少公司行为"):
            advance(self.store, key, now=clock(10))
        self.assertIsNone(self.store.get("paper", key)["as_of"])
        original = advance(self.store, key, now=clock(10))
        self.assertTrue(original["orders"])
        for field in ("orders", "curve", "pending", "return_pct", "source"):
            damaged = json.loads(json.dumps(original))
            if field == "orders":
                damaged["orders"].pop()
            elif field == "curve":
                damaged["curve"][0]["equity"] += .01
            else:
                damaged[field] = "changed"
            rev = self.store.get("paper", key)["rev"]
            record = self.store.put("paper", key, damaged, rev)
            for day in (10, 17):
                with self.assertRaises(Conflict):
                    advance(self.store, key, now=clock(day))
                self.assertEqual(self.store.get("paper", key), record)

    def test_missing_pending_signal_blocks_next_open(self):
        key = activate(self.store, self.three["id"], "600001.SH", now=clock(6, 8))["id"]
        row = advance(self.store, key, now=clock(9))
        self.assertEqual(row["pending"]["side"], "buy")
        self.store.put("paper", key, dict(row, pending=None), row["rev"])
        with self.assertRaises(Conflict):
            advance(self.store, key, now=clock(10))
        self.assertEqual(self.store.get("paper", key)["shares"], 0)

    def test_concurrent_replays_publish_at_most_one_revision(self):
        key = self.open_account()["id"]
        gate = Barrier(2, timeout=5)

        def simultaneous_fetch(*args, **kwargs):
            gate.wait()
            return self.fetch(*args, **kwargs)

        def settle(_):
            try:
                return advance(self.store, key, now=clock(8))
            except Conflict:
                return None

        self.history.side_effect = simultaneous_fetch
        with ThreadPoolExecutor(max_workers=2) as workers:
            winner, = [r for r in workers.map(settle, range(2)) if r]
        self.assertEqual(self.store.get("paper", key), winner)
        self.assertEqual((winner["rev"], len(winner["orders"])), (2, 1))
