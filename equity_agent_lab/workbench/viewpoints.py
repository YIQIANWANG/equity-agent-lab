"""Report-version bound five-role review, deadlines and deterministic settlement."""
from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timedelta

from pydantic import Field

from ..backtest.data import fingerprint
from ..market import SHANGHAI, parse_symbol
from . import calendar_view, opinions, reports, verdict
from .external import ProviderFailure, private_result
from .polling import PollingService
from .store import Conflict
from .theses import Input, Key


class Grant(Input):
    authorized: bool
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")


class Analyze(Grant):
    report_id: Key
    symbol: str


class Retry(Grant):
    rev: int = Field(gt=0)


def clock():
    return datetime.now(SHANGHAI)


def _cutoff(row, now):
    prior = row["rule"]["kind"] == "financial" or (now.hour, now.minute) < (15, 30)
    return (now - timedelta(days=int(prior))).date().isoformat()


def _calendar(tx, row):
    key = row["id"]
    result = row["verdict"]
    deadline = calendar_view.deadline_id("viewpoint", key)
    if tx.find("deleted_deadlines", deadline):
        return
    old = tx.find("deadlines", deadline)
    calendar_view.put_deadline(tx, "viewpoint", key, title=row["title"], symbol=row["symbol"],
                               report_id=row["report_id"], due_on=result["due_on"],
                               done=result["done"], rev=old["rev"] if old else 0,
                               detail=(result["status"] + " · " + row["description"])[:1000])


class Viewpoints(PollingService):
    def __init__(self, chat):
        self.store, self.chat = chat.store, chat
        self.active = {}
        self.checking = set()
        self.timer = None

    def start(self):
        # Older deletions left cached quotes. Only a verified tombstone plus an
        # absent review authorizes removal, never a missing report on its own.
        with self.store.atomic() as tx:
            for marker in tx.snapshot("deleted_viewpoints", skipped=set())["deleted_viewpoints"]:
                if not tx.find("viewpoints", marker["id"]):
                    opinions.erase_steps(tx, marker["id"])
        for row in self.store.all("viewpoints"):
            if row["status"] == "running":
                self._fail(row["id"])
        self.timer = asyncio.create_task(self.poll(clock, 300))

    async def close(self):
        tasks = [*self.active.values()]
        if self.timer:
            tasks.append(self.timer)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _fail(self, key):
        row = self.store.get("viewpoints", key)
        if row["status"] == "running":
            self.store.put("viewpoints", key, dict(row, status="failed",
                           error="评审中断或证据未通过检查。请核对用量及原报告，已完成的意见会保留。若条件已过期，请重新分析。"), row["rev"])

    @staticmethod
    def _new(report, symbol, model_id):
        return {"report_id": report["id"], "title": report["title"], "symbol": symbol,
                "start": clock().date().isoformat(), "status": "running", "opinions": {},
                "report_digest": report["digest"], "model_id": model_id}

    def reserve_import(self, tx, report, symbol, model_id):
        # A newly created, immutable document has exactly one initial panel.
        key = fingerprint(["import-viewpoint", report["id"]])
        if tx.find("deleted_viewpoints", key):
            raise Conflict("该论点已删除，请重新发起研究")
        return tx.put("viewpoints", key, self._new(report, symbol, model_id))

    def submit(self, body, retry=None):
        if not body.authorized:
            raise ValueError("请先授权本次五方评审")
        key = retry or fingerprint(["viewpoints", body.request_id])
        if self.store.find("deleted_viewpoints", key):
            raise Conflict("该论点已删除，如需重新分析请发起新请求")
        old = self.store.find("viewpoints", key)
        if retry:
            if not old:
                raise Conflict("找不到原评审")
            request = fingerprint(["viewpoint-retry", body.request_id])
            digest = fingerprint([key, body.rev, old["model_id"]])
            receipt = self.store.find("viewpoint_retries", request)
            if receipt:
                if receipt["digest"] != digest:
                    raise Conflict("重试编号已用于其他评审或版本")
                return old
            if old["rev"] != body.rev or old["status"] != "failed" or key in self.active:
                raise Conflict("仅能重试最新失败的评审，请刷新后确认")
            report = reports.get_active_report(self.store, old["report_id"])
            if report["digest"] != old["report_digest"]:
                raise Conflict("报告来源已变化")
            self.chat.catalog.resolve(old["model_id"])
            item = dict(old, status="running", error="")
        else:
            report = reports.get_active_report(self.store, body.report_id)
            symbol = parse_symbol(body.symbol).canonical
            if report.get("symbol") and symbol != report["symbol"]:
                raise Conflict("标的与个股报告不一致")
            if old:
                if (old["report_id"], old["symbol"]) != (report["id"], symbol):
                    raise Conflict("请求编号已绑定其他报告或标的")
                return old
            route = self.chat.catalog.resolve(self.chat.catalog.model_for())
            item = self._new(report, symbol, route.id)
        if report["evidence_date"] > clock().date().isoformat():
            raise ValueError("报告证据日期尚未到达")
        if any(r["status"] == "running" and r["report_id"] == report["id"]
               for r in self.store.all("viewpoints")):
            raise Conflict("报告正在评审，请等待完成")
        with self.store.atomic() as tx:
            reports.get_active_report(tx, report["id"])
            if tx.find("deleted_viewpoints", key):
                raise Conflict("该论点已删除")
            if retry:
                # Reserve once with the failed revision before scheduling paid work.
                tx.put("viewpoint_retries", request, {"digest": digest})
            row = tx.put("viewpoints", key, item, old["rev"] if old else 0)
        self.launch(row, report)
        return row

    def launch(self, row, report):
        key = row["id"]
        task = asyncio.create_task(self._run(row, report))
        self.active[key] = task
        task.add_done_callback(lambda _: self.active.pop(key, None))

    async def _run(self, row, report):
        key = row["id"]

        def progress(completed):
            nonlocal row
            reports.get_active_report(self.store, report["id"])
            row = self.store.put("viewpoints", key, dict(row, opinions=completed), row["rev"])

        try:
            panel = await private_result(opinions.review(
                self.chat, report, row["symbol"], row["start"], key=key,
                model_id=row["model_id"], progress=progress))
            # Start counting only after the opinion exists, including after an interrupted run.
            today = clock().date().isoformat()
            rule = verdict.normalize(panel["rule"], today)
            result = {"status": "观察中", "done": False, "due_on": rule["trigger_by"], "reason": "等待后续证据"}
            final = {**row, **panel, "start": today, "description": verdict.describe(rule),
                     "rule": rule, "status": "ready", "verdict": result}
            with self.store.atomic() as tx:
                reports.get_active_report(tx, report["id"])
                tx.put("viewpoints", key, final, row["rev"])
                _calendar(tx, dict(final, id=key))
        except asyncio.CancelledError:
            self._fail(key)
            raise
        except (ProviderFailure, ValueError, LookupError, TypeError, OSError, ArithmeticError, sqlite3.Error):
            self._fail(key)

    async def check(self, key, now):
        row = self.store.get("viewpoints", key)
        if row["status"] != "ready" or key in self.checking:
            raise Conflict("评审或核验尚未完成")
        if row["verdict"]["done"]:
            return row
        self.checking.add(key)
        try:
            result = await asyncio.to_thread(verdict.evaluate, row["symbol"], row["start"], row["rule"], now=now, previous=row["verdict"])
            day = _cutoff(row, now)
            with self.store.atomic() as tx:
                updated = tx.put("viewpoints", key, dict(row, verdict=result, checked=day), row["rev"])
                if result != row["verdict"]:
                    _calendar(tx, updated)
            return updated
        finally:
            self.checking.discard(key)

    async def tick(self, now):
        for row in self.store.all("viewpoints"):
            if (row["status"] == "ready" and not row["verdict"]["done"]
                    and row.get("checked", row["start"]) < _cutoff(row, now)):
                try:
                    await self.check(row["id"], now)
                except (ValueError, OSError, Conflict):
                    continue


def register(app, service):
    @app.get("/api/viewpoints")
    async def index(report_id: Key | None = None):
        return [r for r in service.store.all("viewpoints") if not report_id or r["report_id"] == report_id]

    @app.get("/api/viewpoints/sources")
    def sources():
        # Each report version is immutable. Its own timestamp survives trash and restore.
        rows = service.store.snapshot("reports", "report_status")
        deleted = {r["id"] for r in rows["report_status"] if r["deleted"]}
        result = []
        for raw in rows["reports"]:
            row = reports._public(raw)
            result.append({"id": row["id"], "title": row["title"], "version": row["version"],
                           "updated": row["updated"], "symbol": row.get("symbol"),
                           "deleted": row["id"] in deleted})
        return result

    @app.post("/api/viewpoints")
    async def create(body: Analyze):
        return service.submit(body)

    @app.post("/api/viewpoints/{key}/retry")
    async def retry(key: Key, body: Retry):
        return service.submit(body, retry=key)

    @app.post("/api/viewpoints/{key}/check")
    async def check(key: Key, body: Input):
        return await service.check(key, clock())
