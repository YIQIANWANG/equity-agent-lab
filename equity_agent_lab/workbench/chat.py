"""Single event-loop owner for live DSH turns, shared by the UI and desktop."""
import asyncio
import hashlib
import secrets
import time
import sqlite3
from contextlib import nullcontext
from dataclasses import dataclass, field
from uuid import uuid4

from ..backtest.data import fingerprint
from .store import Conflict
from .context import prompt, resolve
from .models import Catalog, record
from . import agents, tasks, drafts, experiments, preset, dispatch


@dataclass
class Stream:
    events: list = field(default_factory=list)
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    active: str = None
    task: asyncio.Task = None
    pending: tuple = None
    fixed_cursor: str = None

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
        self.pool = None
        self.drafts = {}
        self.experiments = {}

    def require_session(self, key):
        row = self.store.get("sessions", key)
        if row.get("deleted"):
            raise Conflict("会话已删除")
        return row

    def session(self, key):
        self.require_session(key)
        if key not in self.streams:
            self.streams[key] = Stream()
        return self.streams[key]

    def describe(self, row, sent=None):
        stream = self.streams.get(row["id"])
        if sent is None:
            sent = bool(row["id"] and self.store.latest_turn(row["id"]))
        return dict(id=row["id"], title=row["title"], context=row.get("context"),
                    auto_dispatch=row.get("auto_dispatch", False),
                    agent_id=agents.DEFAULT_AGENT if row.get("auto_dispatch") else row.get("agent_id"),
                    model_id=row.get("model_id"), agent_models=row.get("agent_models", {}),
                    role=row.get("role", "chat"),
                    owner=row.get("owner", "web"), epoch=row.get("epoch", 1),
                    sent=bool(sent or row.get("resume") or (stream and (stream.active or stream.events))),
                    archived=row.get("archived", False), active=stream.active if stream else None,
                    seq=len(stream.events) if stream else 0)

    def choose(self, role, model_id=None, *, preview=False):
        # A material's business category is only for provenance and reporting.
        agent = "strategy-research" if role == "job" else agents.DEFAULT_AGENT
        key = self.catalog.model_for(agent) if model_id is None else model_id
        # Material previews can open without a usable default. Never silently switch models.
        if preview and model_id is None and key not in self.catalog.routes:
            return None
        if key is None and (self.run or role != "job"):
            return None
        return self.catalog.resolve(key).id

    def create(self, title, context=None, *, model_id=None, role=None, agent_id=agents.DEFAULT_AGENT,
               request_id=None, preview=False, auto_dispatch=False, model_rev=None):
        session_id = uuid4().hex
        if request_id and not preview:
            session_id = fingerprint(["new-session", request_id])[:32]
            digest = fingerprint([title, context, model_id, role, agent_id] + ([True] if auto_dispatch else []))
            prior = self.store.find("sessions", session_id)
            if prior:
                if prior.get("create_digest") != digest or prior.get("deleted") or prior.get("archived"):
                    raise Conflict("会话请求已使用，请新建会话")
                return self.describe(prior)
        if model_rev is not None and model_rev != self.catalog.rev:
            raise Conflict("模型配置已变更，请前往「模型与服务」刷新设置，确认后再发送")
        if context and role != "job":
            auto_dispatch = True
        if agent_id not in (dispatch.roster() if auto_dispatch else agents.catalog()):
            raise ValueError("研究角色不可用")
        if auto_dispatch:
            agent_id = agents.DEFAULT_AGENT
        # Roll back incidental writes (e.g. seeding example strategies) on preview.
        # Resolve a report and bind it under one lock so a purge cannot race the binding.
        protected = context and (preview or context["kind"] == "report")
        transaction = self.store.atomic(dry_run=preview) if protected else nullcontext(self.store)
        with transaction as store:
            if context:
                label, data = resolve(store, context["kind"], context["id"])
                context = dict(context, label=label)
                if context["kind"] == "retrospective" and store.replaced_sample("retrospectives", context["id"]):
                    context["updated"] = data["updated"]
                if context["kind"] == "pool" and role is None:
                    role = "strategy" if data["pool"] == "strategy" else "stock"
                if context["kind"] == "watch" and context.get("rev") != data["rev"]:
                    raise Conflict("请刷新个股资料并确认当前追踪版本")
                if context["kind"] != "watch" and "rev" in context:
                    raise ValueError("该对象不接受额外版本号")
            role = role or {"strategy": "strategy", "record": "strategy", "lab": "strategy",
                            "watch": "stock"}.get((context or {}).get("kind"), "chat")
            body = dict(title=title, context=context, role=role, agent_id=agent_id,
                        auto_dispatch=auto_dispatch, model_id=self.choose(role, model_id, preview=preview))
            if auto_dispatch:
                # Absence means inherit this conversation, never a later global default.
                body["agent_models"] = {name: key for name, key in self.catalog.defaults.items()
                                        if key and name != agents.DEFAULT_AGENT}
            if preview:
                return self.describe(dict(body, id=""), False)
            if request_id:
                body["create_digest"] = digest
            return self.describe(store.put("sessions", session_id, body), False)

    def check(self, key, owner, epoch, *, allow_archived=False):
        row = self.require_session(key)
        if row.get("archived") and not allow_archived:
            raise Conflict("会话已归档")
        if owner != row.get("owner", "web") or epoch != row.get("epoch", 1):
            raise Conflict("控制权已变化，请刷新会话")
        return row

    def change_status(self, key, action, epoch):
        row = self.check(key, "web", epoch, allow_archived=True)
        stream = self.streams.get(key)
        if stream and (stream.active or stream.pending):
            raise Conflict("请先结束当前对话轮次")
        if action != "delete" and row.get("archived", False) != (action == "restore"):
            raise Conflict("请刷新会话状态")
        updated = self.store.put("sessions", key, dict(row, epoch=epoch+1, archived=action == "archive",
                                                      deleted=action == "delete"), row["rev"])
        if action == "delete" and stream:
            self.streams.pop(key)
            # Only live turns can own in-memory drafts. Keep archived records and receipts.
            for event in stream.events:
                if event["type"] == "user":
                    task_id = tasks.task_id(key + "/" + event["turn"])
                    self.drafts.pop(task_id, None)
                    self.experiments.pop(task_id, None)
        return self.describe(updated)

    def transfer(self, key, owner, epoch):
        row = self.check(key, "desktop" if owner == "web" else "web", epoch)
        updated = self.store.put("sessions", key, dict(row, owner=owner, epoch=epoch+1), row["rev"])
        return self.describe(updated)

    def send(self, key, request, message, *, owner="web", epoch=1, preferred=None):
        row = self.check(key, owner, epoch)
        stream = self.session(key)
        token = key + "/" + request
        automatic = row.get("auto_dispatch", False)
        labels = dispatch.roster() if automatic else {}
        if preferred is not None and preferred not in labels:
            raise ValueError("当前会话不支持该快捷角色")
        digest = (fingerprint([message, preferred]) if preferred is not None
                  else hashlib.sha256(message.encode()).hexdigest())
        prior = self.store.find("turns", token)
        if prior:
            if prior["digest"] != digest:
                raise Conflict("请求编号已占用")
            return {"id": request}
        if stream.active:
            raise Conflict("该会话已有任务在执行")
        route = self.catalog.resolve(row.get("model_id")) if row.get("model_id") or not self.run else None
        if not self.run and self.pool is None:
            from .runtime_pool import RuntimePool
            self.pool = RuntimePool()
        if (not automatic and tasks.plan(message)["kind"] == "strategy" and row.get("agent_id")
                and "stock_backtest" not in agents.catalog()[row["agent_id"]]["tools"]):
            raise ValueError("当前会话的角色不支持策略验证，请新建会话后选择「策略分析」或直接描述回测需求")
        content = prompt(self.store, row.get("context"), message)
        question = content
        methods = {}
        if not self.run and tasks.plan(message)["kind"] == "company":
            methods = preset.company_methods(agents.ROOT)
        task_state = tasks.Task(self.store, token, digest, message)
        if not self.run and task_state.instruction():
            content += "\n任务边界：" + task_state.instruction()
        if methods:
            content += "\n本轮项目 Skill 要点（无需重复加载全文）：\n" + "\n".join(
                f"{name} · {text}" for name, text in methods.items())
        stream.active = request
        stream.emit("user", message)
        if methods:
            stream.emit("tool", "已附 Skill 要点 · " + "、".join(methods))
        started, usage = time.monotonic(), {}

        evidence, final_text = [], []
        first_text = None

        def emit(kind, text):
            nonlocal first_text
            if kind == "delta":
                final_text.append(text)
            elif kind in ("tool","evidence"):
                final_text.clear()
            if kind == "delta" and text and first_text is None:
                first_text = max(0, round((time.monotonic() - started) * 1000))
            if kind == "session":
                row = self.store.get("sessions", key)
                session = dict(row, resume=text)
                if automatic:
                    main = task_state.data["dispatch"][0]["id"]
                    session["resume_agent"] = main
                    session["role_sessions"] = dispatch.bindings(row)
                    session["role_sessions"][main] = dict(resume=text, turn=request)
                self.store.put("sessions", key, session, row["rev"])
            elif kind == "usage":
                usage.clear()
                usage.update(text)
            elif kind in ("delta", "tool"):
                stream.emit(kind, text)
            elif kind == "evidence":
                evidence.append(text)
                if any(r.get("state") in ("ok","partial") for r in text["rows"]):
                    task_state.update(symbol=text["symbol"])
                stream.emit(kind, text["symbol"], rows=text["rows"], links=text.get("links", []),
                            **({"originals":text["originals"]} if "originals" in text else {}))

        emit.activity = task_state.update
        emit.quote_only = task_state.data["kind"] == "quote"

        team = None
        if automatic or task_state.data["tool_limit"] == 0:
            if not automatic:
                fixed = row.get("agent_id") or agents.DEFAULT_AGENT
                labels = {fixed: agents.catalog()[fixed]["label"]}
            team = dispatch.InvestmentAssistant(labels, row, task_state, stream.events, preferred, route,
                                                self.pool, self.run, emit, stream.approve, self.catalog)

        async def execute():
            request_text = content
            if task_state.data["kind"] == "strategy":
                prepared = experiments.prepare(task_state.data, message)
                if prepared["definition"] or experiments.explicit_draft(message):
                    self.experiments[task_state.data["id"]] = prepared
                    task_state.evidence = bool(prepared["definition"] and not prepared["gaps"])
                    emit.preview_only = True
                    if not self.run:
                        request_text += experiments.context(prepared)
            if team:
                await team.execute(message, question, request_text)
            else:
                run = self.run or route.runner(agent_id=row.get("agent_id"), pool=self.pool)
                # Isolated questions don't write to the fixed role's DSH conversation.
                request_text += dispatch.history_prompt(dispatch.recent(stream.events, stream.fixed_cursor))
                await run(request_text, row.get("resume"), emit, stream.approve)
                stream.fixed_cursor = request

        def finished(task):
            status = "cancelled" if task.cancelled() else "error" if task.exception() else "done"
            notice = {"done": "已完成", "cancelled": "已停止",
                      "error": "DSH 运行失败，请检查服务端模型配置、连接和审批超时"}[status]
            if status == "error" and isinstance(task.exception(), dispatch.MissingModel):
                notice = str(task.exception())
            extra = {}
            if automatic and status == "done":
                extra["agent_id"] = task_state.data["dispatch"][0]["id"]
            try:
                if status == "done" and task_state.data["kind"] == "strategy":
                    if task_state.data["id"] not in self.experiments:
                        # A saved version can run via MCP. A quote or a model claim is not a backtest.
                        task_state.evidence = experiments.confirmed_backtest(
                            self.store, message, row.get("context"), evidence)
                        task_state.data["backtested"] = task_state.evidence
                if status == "done" and task_state.data["kind"] == "company":
                    draft = drafts.compose(task_state.data, "".join(final_text), evidence)
                    task_state.evidence = bool(draft)
                    if draft:
                        self.drafts[task_state.data["id"]] = draft
                task_state.update(status=status)
            except (ValueError, sqlite3.Error):
                extra["progress_error"] = True
            try:
                if route and (not team or team.calls):
                    usage["first_text_ms"] = first_text
                    extra["usage"] = record(self.catalog, route, row.get("role", "chat"), started,
                                            status, usage, token, calls=team.calls if team else None)
            except (ValueError, sqlite3.Error):
                extra["usage_error"] = True
            finally:
                stream.emit(status, notice, **extra)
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
        if self.pool is not None:
            await self.pool.close()
            self.pool = None
