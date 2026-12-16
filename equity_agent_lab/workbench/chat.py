"""Single event-loop owner for live DSH turns, shared by the UI and desktop."""
import asyncio
import hashlib
import secrets
import time
import sqlite3
from dataclasses import dataclass, field
from uuid import uuid4

from .store import Conflict
from .context import prompt, resolve
from .models import Catalog, record


@dataclass
class Stream:
    events: list = field(default_factory=list)
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    active: str = None
    task: asyncio.Task = None
    pending: tuple = None

    def emit(self, kind, text, **extra):
        self.events.append(dict(seq=len(self.events) + 1, turn=self.active,
                                type=kind, text=text, **extra))
        self.wake.set()

    async def approve(self, name):
        future = asyncio.get_running_loop().create_future()
        key = secrets.token_hex(16)
        self.pending = key, future
        self.emit("approval", name, approval_id=key)
        try:
            return await asyncio.wait_for(future, 120)
        finally:
            self.pending = None

    async def lines(self, offset):
        import json
        while True:
            while offset < len(self.events):
                yield json.dumps(self.events[offset], ensure_ascii=False) + "\n"
                offset += 1
            if not self.active:
                return
            self.wake.clear()
            await self.wake.wait()


class Chat:
    def __init__(self, store, run, catalog=None):
        self.store, self.run = store, run
        self.catalog = catalog or Catalog(store)
        self.streams = {}

    def session(self, key):
        self.store.get("sessions", key)
        if key not in self.streams:
            self.streams[key] = Stream()
        return self.streams[key]

    def describe(self, row):
        stream = self.streams.get(row["id"])
        return dict(id=row["id"], title=row["title"], context=row.get("context"),
                    model_id=row.get("model_id"), role=row.get("role", "chat"),
                    owner=row.get("owner", "web"), epoch=row.get("epoch", 1),
                    active=stream.active if stream else None,
                    seq=len(stream.events) if stream else 0)

    def choose(self, role, model_id=None):
        key = self.catalog.defaults[role] if model_id is None else model_id
        if key is None and (self.run or role != "job"):
            return None
        return self.catalog.resolve(key).id

    def create(self, title, context=None, *, model_id=None, role=None):
        if context:
            label, data = resolve(self.store, context["kind"], context["id"])
            context = dict(context, label=label)
            if context["kind"] == "pool" and role is None:
                role = "strategy" if data["pool"] == "strategy" else "stock"
            if context["kind"] == "watch" and context.get("rev") != data["rev"]:
                raise Conflict("请刷新个股资料并确认当前追踪版本")
            if context["kind"] != "watch" and "rev" in context:
                raise ValueError("该对象不接受额外版本号")
        role = role or {"strategy": "strategy", "record": "strategy", "lab": "strategy", "watch": "stock",
                        "thesis": "stock", "chain": "stock", "brief": "stock",
                        "review": "stock", "retrospective": "stock"}.get((context or {}).get("kind"), "chat")
        key = self.choose(role, model_id)
        return self.describe(self.store.put("sessions", uuid4().hex, dict(title=title, context=context,
                                                                          role=role, model_id=key)))

    def check(self, key, owner, epoch):
        row = self.store.get("sessions", key)
        if owner != row.get("owner", "web") or epoch != row.get("epoch", 1):
            raise Conflict("控制权已变化，请刷新会话")
        return row

    def transfer(self, key, owner, epoch):
        row = self.store.get("sessions", key)
        if epoch != row.get("epoch", 1) or owner == row.get("owner", "web"):
            raise Conflict("控制权已变化，请刷新会话")
        updated = self.store.put("sessions", key, dict(row, owner=owner, epoch=epoch+1), row["rev"])
        return self.describe(updated)

    def send(self, key, request, message, *, owner="web", epoch=1):
        row = self.check(key, owner, epoch)
        stream = self.session(key)
        token = key + "/" + request
        digest = hashlib.sha256(message.encode()).hexdigest()
        prior = self.store.find("turns", token)
        if prior:
            if prior["digest"] != digest:
                raise Conflict("请求编号已占用")
            return {"id": request}
        if stream.active:
            raise Conflict("该会话已有任务在执行")
        route = self.catalog.resolve(row.get("model_id")) if row.get("model_id") or not self.run else None
        run = self.run or route.runner()
        content = prompt(self.store, row.get("context"), message)
        self.store.put("turns", token, {"digest": digest})
        stream.active = request
        stream.emit("user", message)
        started, usage = time.monotonic(), {}

        def emit(kind, text):
            if kind == "session":
                row = self.store.get("sessions", key)
                self.store.put("sessions", key, dict(row, resume=text), row["rev"])
            elif kind == "usage":
                usage.clear()
                usage.update(text)
            elif kind in ("delta", "tool"):
                stream.emit(kind, text)
            elif kind == "evidence":
                stream.emit(kind, text["symbol"], rows=text["rows"], links=text.get("links", []))

        async def execute():
            await run(content, row.get("resume"), emit, stream.approve)

        def finished(task):
            status = "cancelled" if task.cancelled() else "error" if task.exception() else "done"
            message = {"done": "已完成", "cancelled": "已停止",
                       "error": "DSH 运行失败，请检查服务端模型配置、连接和审批超时"}[status]
            extra = {}
            try:
                if route:
                    extra["usage"] = record(self.catalog, route, row.get("role", "chat"),
                                            started, status, usage, token)
            except (ValueError, sqlite3.Error):
                extra["usage_error"] = True
            finally:
                stream.emit(status, message, **extra)
                stream.active = stream.task = None

        stream.task = asyncio.create_task(execute())
        stream.task.add_done_callback(finished)
        return {"id": request}

    def control(self, key, turn, approval_id=None, allow=False, *, owner="web", epoch=1):
        self.check(key, owner, epoch)
        if approval_id is not None and owner != "web":
            raise Conflict("只能由工作台用户审批")
        stream = self.session(key)
        if stream.active != turn:
            raise Conflict("任务已结束或已切换")
        if approval_id is None:
            stream.task.cancel()
        else:
            if not stream.pending or stream.pending[0] != approval_id or stream.pending[1].done():
                raise Conflict("审批已失效")
            stream.pending[1].set_result(allow)
            stream.emit("decision", "已批准" if allow else "已拒绝")
        return {"ok": True}

    async def close(self):
        tasks = [s.task for s in self.streams.values() if s.task]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
