"""Health and recovery for independent workbench polling loops."""
import sqlite3
from asyncio import sleep
from inspect import isawaitable

from .store import now


class PollingService:
    _retrying = False
    _last_success = None

    async def poll(self, clock, interval):
        while True:
            try:
                result = self.tick(clock())
                if isawaitable(result):
                    await result
            except sqlite3.OperationalError:
                # Poll again at the normal cadence. Never replay a running job,
                # an authorized model request or a pending transaction here.
                self._retrying = True
            else:
                self._retrying = False
                self._last_success = now()
            await sleep(interval)

    def poll_status(self):
        if self.timer is None or self.timer.done():
            state = "stopped"
        else:
            state = "retrying" if self._retrying else "running"
        return {"state": state, "last_success_at": self._last_success}
