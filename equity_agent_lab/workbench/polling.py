"""Health and recovery for independent workbench polling loops."""
import sqlite3
from asyncio import sleep
from inspect import isawaitable

from .store import Conflict, now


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


class RunScheduler(PollingService):
    """Remember only the final record while SQLite is busy, never the work itself."""

    def __init__(self, store, kind):
        self.store, self._run_kind = store, kind
        self._pending = {}

    def _write_terminal(self, row):
        try:
            return self.store.put(self._run_kind, row["id"], row, row["rev"])
        except Conflict:
            # A newer revision owns this run. Never overwrite it on recovery.
            pass

    def finish_run(self, row):
        try:
            return self._write_terminal(row)
        except sqlite3.OperationalError:
            self._pending[row["id"]] = row
            self._retrying = True

    def flush_runs(self, *, closing=False):
        # Leave this and the remaining entries pending if the database is still busy.
        for key, row in list(self._pending.items()):
            try:
                self._write_terminal(row)
            except sqlite3.OperationalError:
                if closing:
                    # On restart, any unfinished row is marked interrupted without replay.
                    return
                raise
            del self._pending[key]
