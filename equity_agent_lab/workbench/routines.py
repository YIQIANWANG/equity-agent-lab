"""Frozen watch routines. Only the process with the workbench lifespan lock may schedule."""
from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, time
from typing import Literal

from pydantic import Field

from .. import market
from ..backtest.data import fingerprint
from . import analysis, reports, routine_strategy, watch
from .external import ProviderFailure, private_result
from .jobs import Input, Revision, Toggle, clock
from .polling import RunScheduler
from .store import Conflict


class Routine(Input):
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    symbol: str | None = Field(default=None, min_length=1, max_length=16)
    group: watch.Group | None = None
    confirmed_symbols: watch.ConfirmedSymbols | None = None
    frequency: Literal["hourly", "daily"]
    action: Literal["refresh", "analyze", "strategy"]
    strategy_id: str | None = Field(default=None, min_length=1, max_length=160)
    model_id: str | None = Field(default=None, pattern="^[0-9a-f]{32}$")
    authorized: bool = False
    daily_limit: int | None = Field(default=None, ge=1, le=100)


class Run(Revision):
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")


def _slot(job, now):
    slots = [time(15, 30)]
    if job["frequency"] == "hourly":
        slots.extend((time(14), time(11, 30), time(10, 30)))
    for at in slots:
        when = datetime.combine(now.date(), at, market.SHANGHAI)
        if datetime.fromisoformat(job["enabled_from"]) <= when <= now:
            return when
    return None


def _key(job, when, request_id=None):
    return fingerprint([job["id"], "manual", request_id] if request_id else
                       [job["id"], "scheduled", when.isoformat()])


def _refresh(symbols):
    # Quote payloads are request-local. Keep only breadth and coverage.
    up = down = flat = warnings = 0
    source = day = None
    for code in symbols:
        _, quote, issues = watch._quote({"symbol": code}, board_row=True)
        current = quote["quote_time"][:10]
        if day and (day != current or source != quote["source"]):
            raise ValueError("行情交易日或来源不一致")
        source, day = quote["source"], current
        change = quote["change_pct"]
        up += change > 0
        down += change < 0
        flat += change == 0
        warnings += bool(issues)
    return f"{day} · {source} · 涨 {up}，跌 {down}，平 {flat}，含警告 {warnings}"


class Routines(RunScheduler):
    def __init__(self, chat):
        super().__init__(chat.store, "routine_runs")
        self.chat = chat
        self.active = {}
        self.timer = self.closed_day = None

    def start(self):
        for row in self.store.all("routine_runs"):
            if row["status"] == "running":
                self._update(row, "interrupted", "服务中断，请核对结果和用量，不自动重试")
        self.timer = asyncio.create_task(self.poll(clock, 30))

    async def close(self):
        tasks = list(self.active.values())
        if self.timer:
            tasks.append(self.timer)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.flush_runs(closing=True)

    def create(self, body):
        key = fingerprint(["routine", body.request_id])
        config = body.model_dump(exclude={"confirmed_symbols"})
        if bool(body.symbol) == bool(body.group):
            raise ValueError("请选择一个自选股或一个分组")
        if bool(body.group) != bool(body.confirmed_symbols):
            raise ValueError("仅自选组任务需要提交已确认的名单")
        with self.store.atomic() as tx:
            return self._create(tx, key, body, config)

    def _create(self, tx, key, body, config):
        prior = tx.find("routines", key)
        if prior:
            if (any(prior[k] != v for k, v in config.items())
                    or body.group and prior["symbols"] != sorted(body.confirmed_symbols)):
                raise Conflict("任务请求编号已占用")
            return prior
        if body.symbol:
            code = market.parse_symbol(body.symbol).canonical
            if code not in watch.group_members(tx, "全部"):
                raise ValueError("股票不在自选中")
            symbols = [code]
        else:
            symbols = watch.group_members(tx, body.group, confirmed=body.confirmed_symbols)
        if len(symbols) > 30:
            raise ValueError("单个任务最多 30 只股票")
        if body.authorized:
            if body.action != "analyze" or not body.model_id or (body.daily_limit or 0) < len(symbols):
                raise ValueError("请为重分析绑定模型，每日调用上限不得少于股票数量")
            self.chat.catalog.resolve(body.model_id)
        elif body.model_id or body.daily_limit:
            raise ValueError("模型任务须单独授权")
        if body.action == "strategy":
            if not body.strategy_id:
                raise ValueError("请选择策略版本")
            routine_strategy.validate(tx, body.strategy_id)
        elif body.strategy_id:
            raise ValueError("仅运行策略时指定版本")
        return tx.put("routines", key, dict(config, symbols=symbols, enabled=False, enabled_from=None))

    def toggle(self, key, body):
        job = self.store.get("routines", key)
        if body.rev != job["rev"]:
            raise Conflict("任务已更新，请重新核对")
        if job["enabled"] == body.enabled:
            return job
        if body.enabled and job["authorized"]:
            self.chat.catalog.resolve(job["model_id"])
        return self.store.put("routines", key, dict(job, enabled=body.enabled,
                              enabled_from=clock().isoformat() if body.enabled else None), body.rev)

    async def tick(self, now):
        self.flush_runs()
        now = now.astimezone(market.SHANGHAI)
        day = now.date()
        if now.weekday() >= 5 or day == self.closed_day:
            return
        pending = []
        for job in self.store.all("routines"):
            if not job["enabled"] or job["id"] in self.active:
                continue
            when = _slot(job, now)
            if when and not self.store.find("routine_runs", _key(job, when)):
                pending.append((job, when))
        if not pending:
            return
        error = ""
        try:
            if day not in await asyncio.to_thread(market.trading_days, day, day):
                self.closed_day = day
                return
        except (ValueError, OSError):
            error = "交易日历不可用，未执行"
        for job, when in pending:
            try:
                self.launch(job["id"], job["rev"], when, error=error)
            except Conflict:
                # Paused or superseded while retrieving the calendar.
                continue

    def launch(self, key, rev, when, request_id=None, *, error=""):
        job = self.store.get("routines", key)
        run_id = _key(job, when, request_id)
        old = self.store.find("routine_runs", run_id)
        if old:
            return old
        if rev != job["rev"] or (not request_id and not job["enabled"]) or key in self.active:
            raise Conflict("任务已更新或仍在运行")
        row = self.store.put("routine_runs", run_id, {
            "routine_id": key, "model_id": job["model_id"], "manual": bool(request_id), "slot": when.isoformat(),
            "status": "failed" if error else "running", "summary": error, "reports": [], "results": []})
        if not error:
            task = asyncio.create_task(self.work(job, row, when))
            self.active[key] = task
            task.add_done_callback(lambda _: self.active.pop(key, None))
        return row

    def _update(self, row, status, summary, **fields):
        self.finish_run(dict(row, status=status, summary=summary, **fields))

    def _reserve(self, job):
        # Consume the allowance before dispatch, including uncertain or interrupted responses.
        day = clock().date().isoformat()
        budget = fingerprint([job["id"], day])
        with self.store.atomic() as tx:
            if tx.get("routines", job["id"])["rev"] != job["rev"]:
                return False
            used = tx.find("routine_usage", budget) or {"rev": 0}
            if used["rev"] >= job["daily_limit"]:
                return False
            tx.put("routine_usage", budget, {"routine_id": job["id"], "day": day}, used["rev"])
        return True

    async def work(self, job, row, when):
        symbols = job["symbols"]
        error = "数据更新失败，请核对来源与行情日期"
        try:
            if job["action"] == "refresh":
                summary = await private_result(asyncio.to_thread(_refresh, symbols))
                self._update(row, "completed", summary)
            elif job["action"] == "strategy":
                error = "策略运行失败，请核对版本与行情覆盖"
                result = await private_result(routine_strategy.run(self.store, symbols, job["strategy_id"], when))
                self._update(row, "completed", result["summary"], results=result["results"])
            else:
                error = "分析中断，请核对数据、模型和每日额度，已完成的报告会保留"
                for code in symbols:
                    if self.store.get("routines", job["id"])["rev"] != job["rev"]:
                        self._update(row, "interrupted", "任务状态变更，后续分析已停止")
                        return
                    body = analysis.Analysis(request_id=fingerprint([row["id"], code]),
                                             symbol=code, kind="both", authorized=job["authorized"])
                    report = await private_result(analysis.analyze(
                        self.chat, body, model_id=job["model_id"], permitted=lambda: self._reserve(job)))
                    links = row["reports"] + [{"symbol": code, "report_id": report["id"]}]
                    with self.store.atomic() as tx:
                        reports.get_active_report(tx, report["id"])
                        row = tx.put("routine_runs", row["id"], dict(
                            row, summary=f"已分析 {len(links)}/{len(symbols)}", reports=links), row["rev"])
                self._update(row, "completed", row["summary"])
        except asyncio.CancelledError:
            self._update(row, "interrupted", "服务中断，请核对结果和用量，不自动重试")
            raise
        except (ProviderFailure, ValueError, LookupError, TypeError, OSError, sqlite3.Error):
            # Never persist upstream content, exception strings or credentials.
            self._update(row, "failed", error)


def register(app, service):
    @app.get("/api/routines")
    async def index():
        snapshot = service.store.snapshot("routines", "routine_runs")
        return {"items": snapshot["routines"], "runs": snapshot["routine_runs"]}

    @app.post("/api/routines")
    async def create(body: Routine):
        return service.create(body)

    @app.post("/api/routines/{key}/toggle")
    async def toggle(key: watch.Key, body: Toggle):
        return service.toggle(key, body)

    @app.post("/api/routines/{key}/run")
    async def run(key: watch.Key, body: Run):
        return service.launch(key, body.rev, clock(), body.request_id)
