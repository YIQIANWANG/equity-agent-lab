"""Offline watch schedules, interruption boundaries and model budgets."""
import asyncio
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

    async def test_manual_request_and_local_only(self):
        job = self.create(action="analyze")
        snapshot = dict(as_of="2025-02-10", source="synthetic", values=[dict(label="MA20", value="5 元")],
                        warnings=[])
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
        params = dict(action="analyze", model_id=self.model, daily_limit=1)
        with self.assertRaises(ValueError):
            self.create(**params)
        with self.assertRaises(ValueError):
            self.create(action="refresh", authorized=True, model_id=self.model, daily_limit=1)
        job = self.toggle(self.create(authorized=True, **params))
        self.mock(watch, "snapshot", return_value=dict(as_of="2025-02-10", source="synthetic", warnings=[],
                                                      values=[dict(label="MA20", value="5 元")]))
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
            return dict(id="unexpected")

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
        response = dict(summary="模拟", results=[dict(symbol="600519.SH", as_of="2025-02-07",
                                                   return_pct=2.0, fills=1)])
        with patch.object(routines.routine_strategy, "run", return_value=response) as run:
            await self.tick(14, 5)
            run.assert_awaited_once_with(self.store, job["symbols"], spec["id"], self.now.replace(minute=0))
        row, = self.store.all("routine_runs")
        self.assertEqual(row["results"], response["results"])
