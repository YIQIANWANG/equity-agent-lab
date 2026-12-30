"""Offline watch schedules, interruption boundaries and model budgets."""
import asyncio
import sqlite3
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

from optional_deps import workbench_imports

with workbench_imports():
    from equity_agent_lab.market import SHANGHAI
    from equity_agent_lab.workbench import models, routines, strategies, watch
    from equity_agent_lab.workbench.chat import Chat
    from equity_agent_lab.workbench.store import Conflict, Store


class RoutineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.chat = Chat(self.store, None)
        self.chat.catalog._register(models.FileModel(provider="synthetic", model="notes"), "file")
        self.model = next(r.id for r in self.chat.catalog.routes.values() if r.model == "notes")
        self.service = routines.Routines(self.chat)
        self.now = datetime(2025, 2, 10, 9, 10, tzinfo=SHANGHAI)
        self.mock(routines, "clock", side_effect=lambda: self.now)
        self.calendar = self.mock(routines.market, "trading_days", return_value={self.now.date()})
        self.quote = self.mock(watch, "_quote", return_value=("样例", {
            "quote_time": self.now.isoformat(), "source": "synthetic", "change_pct": 2.05}, []))
        self.item = watch.create_watch(self.store, watch.Quick(symbol="600519", groups=["样例"]))
        self.base = {"request_id": "job", "group": "样例", "confirmed_symbols": ["600519.SH"],
                     "frequency": "hourly", "action": "refresh"}

    def mock(self, obj, attr, **kwargs):
        patcher = patch.object(obj, attr, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def create(self, **kw):
        return self.service.create(routines.Routine(**dict(self.base, **kw)))

    def toggle(self, job):
        return self.service.toggle(job["id"], routines.Toggle(rev=job["rev"], enabled=not job["enabled"]))

    async def wait(self):
        await asyncio.gather(*self.service.active.values())

    async def tick(self, hour, minute=0):
        self.now = self.now.replace(hour=hour, minute=minute)
        await self.service.tick(self.now)
        await self.wait()

    async def test_scheduled_slots_daily_hourly_freeze_and_recovery(self):
        job = self.create()
        self.assertFalse(job["enabled"])
        self.assertEqual(self.create(), job)
        with self.assertRaises(Conflict):
            self.create(frequency="daily")
        with self.assertRaises(ValueError):
            self.create(request_id="invalid", group=None, confirmed_symbols=None, symbol="000001")
        daily = self.create(request_id="daily", group=None, confirmed_symbols=None, symbol="600519", frequency="daily")
        watch.create_watch(self.store, watch.Quick(symbol="000001", groups=["样例"]))
        await self.service.tick(self.now.replace(hour=16))
        self.calendar.assert_not_called()
        self.toggle(job)
        self.toggle(daily)
        await self.tick(10, 29)
        self.calendar.assert_not_called()
        for h, m in [(10, 30), (11, 30), (12, 30), (13, 40), (14, 0), (15, 29), (15, 30)]:
            await self.tick(h, m)
        rows = self.store.all("routine_runs")
        self.assertEqual(len(rows), 5)
        self.assertEqual(self.quote.call_count, 5)
        self.assertTrue(all(r["status"] == "completed" and "涨 1" in r["summary"] for r in rows))
        self.assertNotIn("2.05", str(rows))
        row = rows[0]
        self.store.put("routine_runs", row["id"], dict(row, status="running"), row["rev"])
        self.service = routines.Routines(self.chat)
        self.service.start()
        try:
            await self.tick(18)
            self.assertEqual(self.store.get("routine_runs", row["id"])["status"], "interrupted")
            self.assertEqual(self.quote.call_count, 5)
        finally:
            await self.service.close()

    async def test_holiday_calendar_failure_and_restart_only_latest(self):
        self.toggle(self.create())
        self.calendar.return_value = set()
        await self.tick(15, 31)
        self.assertFalse(self.store.all("routine_runs"))
        self.now = self.now.replace(day=11)
        self.calendar.side_effect = OSError("sensitive")
        await self.tick(14, 1)
        await self.tick(14, 20)
        row, = self.store.all("routine_runs")
        self.assertEqual(row["status"], "failed")
        self.assertNotIn("sensitive", str(row))
        self.assertIn("14:00", row["slot"])
        self.quote.assert_not_called()

    async def test_provider_failure_releases_slot_and_hides_details(self):
        class QuoteFailure(Exception):
            pass

        marker = "private-quote-marker"
        job = self.toggle(self.create())
        self.quote.side_effect = QuoteFailure(marker)
        # Keep all warnings visible, without treating asyncio's 100 ms debug timer as a provider log.
        with patch.object(asyncio.get_running_loop(), "slow_callback_duration", 1.0), self.assertNoLogs(level="WARNING"):
            await self.tick(10, 31)
        row, = self.store.all("routine_runs")
        self.assertEqual(row["status"], "failed")
        self.assertIn("数据更新失败", row["summary"])
        self.assertNotIn(marker, str(row))
        self.assertNotIn(job["id"], self.service.active)
        self.quote.side_effect = None
        await self.tick(11, 31)
        self.assertEqual(self.quote.call_count, 2)
        self.assertCountEqual([r["status"] for r in self.store.all("routine_runs")], ["failed", "completed"])
        self.assertNotIn(job["id"], self.service.active)

    async def test_locked_terminal_is_recovered_without_repeating_quote(self):
        job = self.toggle(self.create())
        lock = sqlite3.connect(self.store.path, check_same_thread=False)
        self.addCleanup(lock.close)

        def block_write(*args, **kwargs):
            lock.execute("BEGIN IMMEDIATE")
            return self.quote.return_value

        connect = sqlite3.connect
        self.quote.side_effect = block_write
        with patch.object(sqlite3, "connect", side_effect=lambda path: connect(path, timeout=.02)):
            await self.tick(10, 31)
            self.assertNotIn(job["id"], self.service.active)
            row, = self.store.all("routine_runs")
            self.assertEqual(row["status"], "running")
            with self.assertRaises(sqlite3.OperationalError):
                await self.tick(10, 32)
        self.quote.side_effect = None
        lock.rollback()
        await self.tick(10, 33)
        done = self.store.get("routine_runs", row["id"])
        self.assertEqual(done["status"], "completed")
        self.assertIn("涨 1", done["summary"])
        self.quote.assert_called_once()
        await self.tick(11, 31)
        self.assertEqual(self.quote.call_count, 2)
        self.assertEqual(self.store.get("routine_runs", row["id"]), done)

    async def test_model_terminal_flush_on_weekend_preserves_budget_and_report(self):
        job = self.create(action="analyze", model_id=self.model, authorized=True, daily_limit=1)
        self.mock(watch, "snapshot", return_value={"as_of": "2025-02-10", "source": "synthetic", "warnings": [],
                                                     "values": [{"label": "MA20", "value": "5 元"}]})
        put = self.store.put

        def locked(kind, key, body, rev=0):
            if kind == "routine_runs" and body["status"] == "completed":
                raise sqlite3.OperationalError("database is locked")
            return put(kind, key, body, rev)

        with patch.object(routines.analysis.writing, "generate", return_value="风险待核验") as generate:
            with patch.object(self.store, "put", side_effect=locked):
                self.service.launch(job["id"], job["rev"], self.now, "once")
                await self.wait()
            self.now = self.now.replace(day=15)
            await self.tick(16)
            saved = self.service.launch(job["id"], job["rev"], self.now, "once")
            self.assertEqual(saved["status"], "completed")
            self.assertEqual(saved["reports"][0]["report_id"], self.store.all("reports")[0]["id"])
            self.assertEqual(self.store.all("routine_usage")[0]["rev"], 1)
            generate.assert_awaited_once()

    async def test_busy_failed_run_does_not_overwrite_newer_status(self):
        job = self.create()
        self.quote.side_effect = OSError("private")
        row = self.service.launch(job["id"], job["rev"], self.now, "manual")
        with patch.object(self.store, "put", side_effect=sqlite3.OperationalError("busy")):
            await self.wait()
        newer = self.store.put("routine_runs", row["id"], dict(row, status="interrupted"), row["rev"])
        await self.tick(15, 31)
        self.assertEqual(self.store.get("routine_runs", row["id"]), newer)
        self.quote.assert_called_once()

    async def test_close_flushes_pending_failure_once_when_writable(self):
        job = self.create()
        self.quote.side_effect = OSError("private")
        row = self.service.launch(job["id"], job["rev"], self.now, "manual")
        with patch.object(self.store, "put", side_effect=sqlite3.OperationalError("busy")):
            await self.wait()
        await self.service.close()
        failed = self.store.get("routine_runs", row["id"])
        self.assertEqual(failed["status"], "failed")
        self.assertNotIn("private", str(failed))
        self.quote.assert_called_once()

    async def test_manual_request_and_local_only(self):
        job = self.create(action="analyze")
        snapshot = {"as_of": "2025-02-10", "source": "synthetic", "values": [{"label": "MA20", "value": "5 元"}],
                    "warnings": []}
        self.mock(watch, "snapshot", return_value=snapshot)
        with patch.object(routines.analysis.writing, "generate") as generate:
            row = self.service.launch(job["id"], 1, self.now, "one")
            self.assertEqual(self.service.launch(job["id"], 1, self.now, "one"), row)
            await self.wait()
            result = self.service.launch(job["id"], 1, self.now, "one")
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["reports"][0]["report_id"], self.store.all("reports")[0]["id"])
            generate.assert_not_called()
        self.assertEqual(len(self.store.all("routine_runs")), 1)

    async def test_model_opt_in_pause_and_budget_survives_restart(self):
        params = {"action": "analyze", "model_id": self.model, "daily_limit": 1}
        with self.assertRaises(ValueError):
            self.create(**params)
        with self.assertRaises(ValueError):
            self.create(action="refresh", authorized=True, model_id=self.model, daily_limit=1)
        job = self.toggle(self.create(authorized=True, **params))
        self.mock(watch, "snapshot", return_value={"as_of": "2025-02-10", "source": "synthetic", "warnings": [],
                                                      "values": [{"label": "MA20", "value": "5 元"}]})
        with patch.object(routines.analysis.writing, "generate", return_value="风险待核验") as generate:
            await self.tick(10, 31)
            self.assertEqual(generate.call_args.kwargs["model_id"], self.model)
            self.service = routines.Routines(self.chat)
            await self.tick(11, 31)
            self.service.launch(job["id"], job["rev"], self.now, "manual")
            await self.wait()
            self.assertEqual(generate.call_count, 1)
            self.assertEqual(len(self.store.all("reports")), 1)
            self.now = self.now.replace(day=11)
            self.assertTrue(self.service._reserve(job))
            self.now = self.now.replace(day=12)
            self.toggle(job)
            self.assertFalse(self.service._reserve(job))
            with self.assertRaises(Conflict):
                self.service.launch(job["id"], job["rev"], self.now, "stale")

    async def test_pause_before_model_dispatch(self):
        job = self.toggle(self.create(action="analyze", model_id=self.model, authorized=True, daily_limit=1))
        started, release = asyncio.Event(), asyncio.Event()

        async def analyze(chat, body, *, model_id, permitted):
            started.set()
            await release.wait()
            if not permitted():
                raise Conflict("授权已撤销")
            return {"id": "unexpected"}

        with patch.object(routines.analysis, "analyze", side_effect=analyze):
            self.service.launch(job["id"], job["rev"], self.now, "manual")
            await started.wait()
            self.toggle(job)
            release.set()
            await self.wait()
        row, = self.store.all("routine_runs")
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["reports"], [])
        self.assertEqual(self.store.all("routine_usage"), [])

    async def test_strategy_uses_bound_version_and_frozen_symbols(self):
        spec = strategies.strategies(self.store)[0]
        job = self.toggle(self.create(action="strategy", strategy_id=spec["id"]))
        response = {"summary": "模拟", "results": [{"symbol": "600519.SH", "as_of": "2025-02-07",
                                                   "return_pct": 2.0, "fills": 1}]}
        with patch.object(routines.routine_strategy, "run", return_value=response) as run:
            await self.tick(14, 5)
            run.assert_awaited_once_with(self.store, job["symbols"], spec["id"], self.now.replace(minute=0))
        row, = self.store.all("routine_runs")
        self.assertEqual(row["results"], response["results"])
