"""A local scheduler. The workbench lifespan lock owns all jobs and DSH writers."""
from __future__ import annotations

import asyncio
import sqlite3
from datetime import date, datetime, time

from pydantic import BaseModel, ConfigDict, Field

from ..backtest.data import fingerprint
from ..market.common import SHANGHAI
from ..periodic import runner
from . import screening
from .external import ProviderFailure, private_result
from .polling import RunScheduler
from .store import Conflict


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Job(Input):
    name: str = Field(min_length=1, max_length=80)
    at: str = Field(pattern=r"^(?:15:[3-5][0-9]|1[6-9]:[0-5][0-9]|2[0-3]:[0-5][0-9])$")
    window_days: int = Field(ge=2)
    plan: dict
    analyze: bool
    model_id: str | None = Field(default=None, pattern="^[0-9a-f]{32}$")


class Revision(Input):
    rev: int = Field(gt=0)


class Toggle(Revision):
    enabled: bool


class ChangeModel(Revision):
    model_id: str = Field(pattern="^[0-9a-f]{32}$")


class Request(Revision):
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")


def clock():
    return datetime.now(SHANGHAI)


class Scheduler(RunScheduler):
    def __init__(self, store, chat):
        super().__init__(store, "runs")
        self.chat = chat
        self.active = set()
        self.timer = None

    def start(self):
        # Only called after obtaining the exclusive workbench lock.
        for row in self.store.all("runs"):
            if row["status"] == "running":
                self.update(row, status="failed", error="服务中断，请核对结果后手动重试")
        self.timer = asyncio.create_task(self.poll(clock, 15))

    async def close(self):
        tasks = [self.timer, *self.active] if self.timer else list(self.active)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.flush_runs(closing=True)
        self.timer = None

    def tick(self, now):
        self.flush_runs()
        now = now.astimezone(SHANGHAI)
        if now.weekday() >= 5:
            return
        for job in self.store.all("jobs"):
            if not job["enabled"]:
                continue
            slot = datetime.combine(now.date(), time.fromisoformat(job["at"]), SHANGHAI)
            if datetime.fromisoformat(job["enabled_from"]) <= slot <= now:
                self.launch(job, day=slot.date().isoformat())

    def launch(self, job, *, day=None, request_id=None, rev=None):
        key = fingerprint([job["id"], "manual", request_id] if request_id else
                          [job["id"], "scheduled", day])
        prior = self.store.find("runs", key)
        if prior:
            return prior
        if request_id and rev != job["rev"]:
            raise Conflict("任务已更新，请核对分析模型后再执行")
        row = self.store.put("runs", key, {
            "model_id": job.get("model_id"),
            "job_id": job["id"], "day": day, "attempt": 1, "manual": bool(request_id),
            "requested_at": clock().isoformat(), "status": "running", "error": None,
            "result_id": None, "session_id": None, "failures": [],
        })
        return self.submit(job, row)

    def submit(self, job, row):
        task = asyncio.create_task(self.work(job, row))
        self.active.add(task)
        task.add_done_callback(self.active.discard)
        return row

    def update(self, row, **fields):
        if fields.get("status") == "failed":
            fields["failures"] = row["failures"] + [
                {"attempt": row["attempt"], "at": clock().isoformat(), "error": fields["error"]}]
        updated = {**row, **fields}
        if updated["status"] != "running":
            return self.finish_run(updated)
        return self.store.put("runs", row["id"], updated, row["rev"])

    def retry(self, key, rev):
        row = self.store.get("runs", key)
        if row["rev"] != rev or row["status"] != "failed":
            raise Conflict("只有最新失败记录可以重试")
        job = self.store.get("jobs", row["job_id"])
        if row.get("model_id") and row["model_id"] not in self.chat.catalog.routes:
            raise Conflict("原分析模型已停用或移除，请核对任务模型后发起新执行")
        sid = row["session_id"]
        if sid:
            session = self.store.get("sessions", sid)
            stream = self.chat.streams.get(sid)
            if session.get("owner", "web") != "web" or (stream and (stream.active or stream.pending)):
                raise Conflict("原会话正在使用中，请先结束对话或交还工作台控制权")
            # Only an explicit retry can replace a hidden session. Keep the run's
            # original screening result and model even if the job has been rebound.
            if session.get("archived") or session.get("deleted"):
                sid = None
        row = self.update(row, status="running", error=None, attempt=row["attempt"] + 1, session_id=sid)
        return self.submit(job, row)

    async def work(self, job, row):
        stage = "交易日历不可用"
        try:
            if job["analyze"] and (row.get("model_id") or not self.chat.run):
                stage = "本次任务未绑定可用模型，请停用任务并重新指定模型后发起新执行"
                self.chat.catalog.resolve(row.get("model_id"))
                stage = "交易日历不可用"
            if row["day"] is None:
                # Manual retries refer to the same requested close, even on another day.
                last = await private_result(asyncio.to_thread(
                    runner.latest_close, datetime.fromisoformat(row["requested_at"])))
                row = self.update(row, day=last.isoformat())
            if not row["result_id"]:
                stage = "选股或保存失败，请核对股票池、披露覆盖和数据源"
                result = await private_result(asyncio.to_thread(
                    screening.compute, job["plan"], job["window_days"], date.fromisoformat(row["day"])))
                result_id = screening.publish(self.store, result)
                if result_id is None:
                    self.update(row, status="skipped")
                    return
                row = self.update(row, result_id=result_id)
            if job["analyze"]:
                stage = "DSH 后续分析失败，请检查运行环境、待审批操作或会话状态"
                sid = row["session_id"]
                if not sid:
                    ref = {"kind": "record", "id": row["result_id"]}
                    key = row.get("model_id")
                    sid = self.chat.create("定时选股 " + row["day"], ref, model_id=key, role="job")["id"]
                    row = self.update(row, session_id=sid)
                turn = fingerprint([row["id"], row["attempt"]])
                self.chat.send(sid, turn, "仅根据关联选股记录分析入选原因、证据缺口与风险。"
                               "仅使用可核实的真实数据，缺失时说明原因，不执行交易，不向外部发送资料。",
                               epoch=self.store.get("sessions", sid).get("epoch", 1))
                stream = self.chat.session(sid)
                await asyncio.gather(stream.task, return_exceptions=True)
                last = next(e for e in reversed(stream.events) if e["turn"] == turn)
                if last["type"] != "done":
                    raise ValueError
            self.update(row, status="succeeded")
        except asyncio.CancelledError:
            self.update(row, status="failed", error="服务中断，请核对结果后手动重试")
            raise
        except (ProviderFailure, ValueError, LookupError, TypeError, OSError, sqlite3.Error, StopIteration):
            # Do not persist upstream payloads, model errors, file paths or credentials.
            self.update(row, status="failed", error=stage)


def job_id(body: Job):
    return fingerprint(["screen-v1", body.plan, body.window_days, body.at])


def create_job(store, chat, body: Job):
    screening.check(body.plan, body.window_days)
    config = body.model_dump()
    if body.analyze:
        config["model_id"] = chat.choose("job", body.model_id)
    elif body.model_id:
        raise ValueError("未启用后续分析，不能指定模型")
    key = job_id(body)
    return store.put("jobs", key, dict(config, enabled=False, enabled_from=None))


def register(app, scheduler):
    store = scheduler.store

    @app.get("/api/jobs")
    async def jobs():
        return store.all("jobs")

    @app.post("/api/jobs")
    async def create(body: Job):
        return create_job(store, scheduler.chat, body)

    @app.post("/api/jobs/{key}/model")
    async def change_model(key: str, body: ChangeModel):
        job = store.get("jobs", key)
        if not job["analyze"] or job["enabled"] or any(
                r["job_id"] == key and r["status"] == "running" for r in store.all("runs")):
            raise Conflict("仅可修改已停用的 AI 分析任务")
        model_id = scheduler.chat.choose("job", body.model_id)
        return store.put("jobs", key, dict(job, model_id=model_id), rev=body.rev)

    @app.post("/api/jobs/{key}/toggle")
    async def toggle(key: str, body: Toggle):
        job = store.get("jobs", key)
        if body.rev != job["rev"]:
            raise Conflict("任务已更新")
        if body.enabled == job["enabled"]:
            return job
        if body.enabled and job["analyze"] and not scheduler.chat.run:
            scheduler.chat.catalog.resolve(job.get("model_id"))
        return store.put("jobs", key, dict(job, enabled=body.enabled,
                         enabled_from=clock().isoformat() if body.enabled else None), rev=body.rev)

    @app.post("/api/jobs/{key}/run")
    async def run(key: str, body: Request):
        return scheduler.launch(store.get("jobs", key), request_id=body.request_id, rev=body.rev)

    @app.get("/api/jobs/runs")
    async def runs():
        rows = store.all("runs")
        hidden = {r["id"] for r in store.all("sessions") if r.get("deleted") or r.get("archived")}
        return [dict(r, session_id=None) if r["session_id"] in hidden else r for r in rows]

    @app.post("/api/jobs/runs/{key}/retry")
    async def retry(key: str, body: Revision):
        return scheduler.retry(key, body.rev)
