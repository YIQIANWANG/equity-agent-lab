"""Liveness is per polling loop. Exercise failures without scheduling real jobs."""
import asyncio
import sqlite3
from datetime import datetime
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab.market import SHANGHAI
from equity_agent_lab.workbench import routines


class SchedulerHealth(ServiceCase):
    def health(self):
        return self.api.get("/api/health").raise_for_status().json()

    def test_stopped_background_loop_cannot_hide_behind_screening(self):
        self.assertTrue(self.health()["scheduler"])
        self.api.portal.call(self.app.state.simulation.close)
        health = self.health()
        self.assertFalse(health["scheduler"])
        self.assertEqual(health["schedulers"]["simulation"]["state"], "stopped")
        self.assertEqual(health["schedulers"]["jobs"]["state"], "running")

    def test_temporary_database_lock_recovers_after_next_poll(self):
        service = self.app.state.routines
        self.api.portal.call(service.close)
        day = datetime(2026, 12, 23, 9, tzinfo=SHANGHAI)
        original = service.store.all
        reads = []

        def read(kind, *args, **kwargs):
            if kind == "routines":
                reads.append(kind)
                if len(reads) == 1:
                    raise sqlite3.OperationalError("database is locked")
            return original(kind, *args, **kwargs)

        async def exercise():
            first, release, second = asyncio.Event(), asyncio.Event(), asyncio.Event()

            async def wait(seconds):
                self.assertEqual(seconds, 30)
                if not first.is_set():
                    first.set()
                    await release.wait()
                else:
                    second.set()
                    await asyncio.Event().wait()

            with patch.object(service.store, "all", side_effect=read), \
                    patch.object(routines, "clock", return_value=day), \
                    patch("equity_agent_lab.workbench.polling.sleep", wait):
                service.start()
                try:
                    await asyncio.wait_for(first.wait(), 2)
                    self.assertEqual(service.poll_status()["state"], "retrying")
                    self.assertFalse(service.timer.done())
                    release.set()
                    await asyncio.wait_for(second.wait(), 2)
                    status = service.poll_status()
                    self.assertEqual(status["state"], "running")
                    self.assertIsNotNone(status["last_success_at"])
                finally:
                    await service.close()
                self.assertTrue(service.timer.cancelled())

        self.api.portal.call(exercise)
        self.assertEqual(len(reads), 2)
        self.assertEqual(self.store.all("routine_runs"), [])
