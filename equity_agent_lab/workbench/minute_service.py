"""Account polling lives inside the workbench lock, independently of watch routines."""
import asyncio
from datetime import datetime, time, timedelta
from decimal import Decimal

from ..market import SHANGHAI, DataError
from . import minute_paper as paper
from .jobs import Input, Revision
from .polling import PollingService
from .store import Conflict
from .watch import Key


def clock():
    return datetime.now(SHANGHAI)


def leaders(accounts, now):
    """Do not rank a partial strategy or use a previous session in today's list."""
    day = now.astimezone(SHANGHAI).date()
    today = day.isoformat()
    result = {"today": today, "items": [], "pending": []}
    if day.weekday() >= 5:
        return result
    by_name = {}
    for account in accounts:
        if not paper.eligible(account, day):
            continue
        entry = next((d for d in reversed(account["days"]) if d["date"] == today), None)
        if not entry and (account.get("checked_through") or "") >= today:
            continue  # Verified holiday.
        name = account["strategy"]["name"]
        by_name.setdefault(name, []).append((account["id"], entry))
    for name, rows in sorted(by_name.items()):
        if (now.astimezone(SHANGHAI).time() < time(15, 30)
                or any(not item or not item.get("opening") or item["opening"] <= 0 for _, item in rows)):
            result["pending"].append(name)
            continue
        opening = sum(Decimal(str(d["opening"])) for _, d in rows)
        profit = sum(Decimal(str(d["profit"])) for _, d in rows)
        result["items"].append({"id": rows[0][0], "name": name, "opening": float(opening), "profit": float(profit),
                                "return_pct": float(profit * 100 / opening), "accounts": len(rows)})
    result["items"].sort(key=lambda item: (-item["return_pct"], item["name"]))
    result["items"] = result["items"][:3]
    return result


class MinuteService(PollingService):
    def __init__(self, store):
        self.store = store
        self.active = {}
        self.errors = {}
        self.timer = None
        self.limit = None

    def start(self):
        # Python 3.9 binds this semaphore to the loop where it is constructed.
        self.limit = asyncio.Semaphore(2)
        self.timer = asyncio.create_task(self.poll(clock, 15))

    async def close(self):
        if self.timer:
            self.timer.cancel()
            await asyncio.gather(self.timer, return_exceptions=True)
        # A worker thread can still commit a checkpoint after asyncio cancellation.
        # Drain it before releasing the workbench's exclusive process lock.
        await asyncio.gather(*list(self.active.values()), return_exceptions=True)

    def public(self, row):
        key = row["id"]
        issue = self.errors.get(key)
        return dict(row, running=key in self.active, error=issue[1] if issue else "")

    def launch(self, key, now):
        if key in self.active:
            return self.active[key]
        task = asyncio.create_task(self._update(key, now))
        self.active[key] = task
        return task

    async def _update(self, key, now):
        try:
            async with self.limit:
                result, = await asyncio.gather(
                    asyncio.to_thread(paper.advance, self.store, key, now), return_exceptions=True)
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, Exception):
                message = "更新失败，请检查交易日历、分钟行情覆盖及账户状态"
                if isinstance(result, DataError) or type(result) is ValueError:
                    message = str(result)[:240]
                self.errors[key] = (now + timedelta(minutes=2), message)
            else:
                self.errors.pop(key, None)
        finally:
            self.active.pop(key, None)

    def tick(self, now):
        for row in self.store.all("minute_paper"):
            key = row["id"]
            if key in self.active or (key in self.errors and now < self.errors[key][0]):
                continue
            try:
                if paper.due(paper.checked(row), now):
                    self.launch(key, now)
            except (ValueError, KeyError, TypeError):
                self.errors[key] = (now + timedelta(minutes=2), "账户记录校验失败，已停止推进")


def register(app, service):
    store = service.store

    @app.get("/api/minute-paper")
    async def accounts():
        return {"items": [service.public(paper.checked(r)) for r in store.all("minute_paper")]}

    @app.get("/api/minute-paper/leaders")
    def top():
        return leaders([paper.checked(r) for r in store.all("minute_paper")], clock())

    @app.post("/api/minute-paper")
    async def create(body: paper.Activation):
        return service.public(paper.create(store, body, clock()))

    @app.post("/api/minute-paper/{key}/advance")
    async def advance(key: Key, body: Input):
        paper.checked(store.get("minute_paper", key))
        await asyncio.shield(service.launch(key, clock()))
        return service.public(paper.checked(store.get("minute_paper", key)))

    @app.post("/api/minute-paper/{key}/stop")
    async def stop(key: Key, body: Revision):
        if key in service.active:
            raise Conflict("正在更新账户，请等待完成后再终止")
        return service.public(paper.stop(store, key, body.rev, clock()))
