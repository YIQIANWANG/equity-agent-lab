"""Same-origin, single-process workbench."""
from __future__ import annotations

import fcntl
import os
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import (
    agents,
    analysis,
    archive,
    calendar_view,
    chains,
    dashboard,
    desktop,
    events,
    followup,
    jobs,
    lab,
    minute_service,
    minute_strategies,
    minute_validation,
    models,
    paper,
    pools,
    removals,
    reports,
    retrospectives,
    reviews,
    routines,
    sources,
    stock_research,
    task_reviews,
    tasks,
    theses,
    validation,
    viewpoints,
    watch,
)
from .chat import Chat
from .context import related, visible_record, visible_records
from .store import Conflict, Store
from .strategies import create_strategy, strategies

ROOT = Path(__file__).resolve().parents[2]
Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Reference(Input):
    kind: Key
    id: Key
    rev: int | None = Field(default=None, gt=0, strict=True)


class Session(Input):
    request_id: Key | None = None
    agent_id: Key = agents.DEFAULT_AGENT
    auto_dispatch: StrictBool = False
    title: str = Field(min_length=1, max_length=100)
    context: Reference | None = None
    model_id: Key | None = None
    model_rev: int | None = Field(default=None, ge=0, strict=True)
    role: Literal["chat", "stock", "strategy"] | None = None


class Epoch(Input):
    epoch: int = Field(default=1, gt=0, strict=True)


class SessionStatus(Epoch):
    action: Literal["archive", "restore", "delete"]


class Handoff(Epoch):
    owner: Literal["desktop", "web"]


class Turn(Epoch):
    preferred_agent: Key | None = None
    request_id: Key
    message: str = Field(min_length=1, max_length=16000)


class Activation(Input):
    strategy_id: Key
    symbol: str = Field(min_length=1, max_length=16)


class Control(Epoch):
    turn: Key


class Approval(Control):
    approval_id: Key
    allow: StrictBool


def error(status, message):
    return JSONResponse({"detail": message}, status_code=status)


def create_app(root=ROOT, run=None, *, bridge=None):
    if bridge is None:
        bridge = os.environ.get("EAL_DESKTOP_ENABLED") == "1" and Path(root) == ROOT
    store = Store(root)
    catalog = models.Catalog(store, local=Path(root) == ROOT)
    chat = Chat(store, run, catalog)
    scheduler = jobs.Scheduler(store, chat)
    panel = reviews.Reviews(chat)
    decisions = viewpoints.Viewpoints(chat)
    scheduled = routines.Routines(chat)
    simulation = minute_service.MinuteService(store)
    token = secrets.token_hex(32)

    @asynccontextmanager
    async def lifespan(app):
        with (store.path.parent / "server.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with desktop.channel(store, bridge) as secret:
                app.state.desktop_secret = secret
                decisions.start()
                scheduled.start()
                simulation.start()
                scheduler.start()
                try:
                    yield
                finally:
                    app.state.desktop_secret = None
                    await simulation.close()
                    await scheduled.close()
                    await decisions.close()
                    await panel.close()
                    await scheduler.close()
                    await chat.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.chat, app.state.store = chat, store
    app.state.reviews = panel

    @app.middleware("http")
    async def local_only(request, call_next):
        host = request.headers.get("host", "")
        if not re.fullmatch(r"(localhost|127\.0\.0\.1)(:[0-9]{1,5})?", host):
            return error(403, "仅允许本机访问")
        origin = request.headers.get("origin")
        if (origin and origin != "http://" + host) or request.headers.get("sec-fetch-site") == "cross-site":
            return error(403, "不允许跨站请求")
        path = request.url.path
        if path.startswith("/api/desktop/"):
            secret = getattr(app.state, "desktop_secret", None)
            key = request.headers.get("x-lab-desktop", "")
            if not secret or origin or not secrets.compare_digest(key.encode(), secret.encode()):
                return error(403, "未授权桌面控制")
        elif (path.startswith("/api") and path != "/api/bootstrap"
              and not secrets.compare_digest(request.headers.get("x-lab-token", "").encode(), token.encode())):
            return error(403, "会话已失效，请刷新")
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data:; "
                                                       "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return error(422, "请求字段或格式不正确")

    @app.exception_handler(ValueError)
    async def invalid_value(request, exc):
        return error(409 if isinstance(exc, Conflict) else 400, str(exc)[:250])

    @app.get("/api/bootstrap")
    async def bootstrap():
        return {"token": token, "desktop": bridge, "model": catalog.pin}

    tasks.register(app, chat)
    archive.register(app, chat)

    @app.get("/api/agents")
    async def available_agents():
        return {"default": agents.DEFAULT_AGENT, "items": [
            {k: item[k] for k in ("id", "label", "tools", "children")}
            for item in agents.catalog().values()]}

    @app.get("/api/sessions")
    async def sessions():
        return [chat.describe(row, sent) for row, sent in store.sessions() if not row.get("deleted")]

    @app.post("/api/sessions/preview")
    async def preview(body: Session):
        return chat.create(**body.model_dump(exclude_none=True), preview=True)

    @app.post("/api/sessions")
    async def create(body: Session):
        return chat.create(**body.model_dump(exclude_none=True))

    @app.post("/api/sessions/{key}/status")
    async def session_status(key: Key, body: SessionStatus):
        return chat.change_status(key, body.action, body.epoch)

    @app.post("/api/sessions/{key}/turns")
    async def send(key: Key, body: Turn):
        return chat.send(key, body.request_id, body.message, epoch=body.epoch, preferred=body.preferred_agent)

    @app.post("/api/sessions/{key}/cancel")
    async def cancel(key: Key, body: Control):
        return chat.control(key, body.turn, epoch=body.epoch)

    @app.post("/api/sessions/{key}/approval")
    async def approve(key: Key, body: Approval):
        return chat.control(key, body.turn, body.approval_id, body.allow, epoch=body.epoch)

    @app.post("/api/sessions/{key}/handoff")
    async def handoff(key: Key, body: Handoff):
        if not bridge:
            return error(403, "桌面扩展未启用")
        return chat.transfer(key, body.owner, body.epoch)

    @app.get("/api/desktop/sessions")
    async def grants():
        return [chat.describe(r) for r in store.all("sessions") if r.get("owner") == "desktop"]

    @app.post("/api/desktop/sessions/{key}/status")
    async def status(key: Key, body: Epoch):
        row = chat.check(key, "desktop", body.epoch)
        stream = chat.session(key)
        return {**chat.describe(row), "awaiting_user": bool(stream.pending),
                "last_event": stream.events[-1]["type"] if stream.events else None}

    @app.post("/api/desktop/sessions/{key}/turns")
    async def desktop_turn(key: Key, body: Turn):
        return chat.send(key, body.request_id, body.message, owner="desktop", epoch=body.epoch,
                         preferred=body.preferred_agent)

    @app.post("/api/desktop/sessions/{key}/cancel")
    async def desktop_stop(key: Key, body: Control):
        return chat.control(key, body.turn, owner="desktop", epoch=body.epoch)

    @app.post("/api/desktop/sessions/{key}/release")
    async def release(key: Key, body: Epoch):
        chat.check(key, "desktop", body.epoch)
        return chat.transfer(key, "web", body.epoch)

    @app.get("/api/sessions/{key}/events")
    async def session_events(key: Key, after: int = Query(0, ge=0)):
        return StreamingResponse(chat.session(key).lines(after), media_type="application/x-ndjson")

    @app.get("/api/strategies")
    def strategy_catalog():
        return strategies(store)

    @app.post("/api/strategies")
    def save_strategy(body: dict):
        return create_strategy(store, body)

    @app.get("/api/strategies/{key}/records")
    def linked_records(key: Key):
        return related(store, key)

    @app.get("/api/records")
    def records():
        return visible_records(store)

    @app.get("/api/records/{key}")
    def record(key: Key, view: bool = False):
        result = visible_record(store, key)
        return {"record": result, "synthetic": False} if view else result

    @app.get("/api/paper")
    def accounts():
        return store.all("paper")

    @app.post("/api/paper")
    def activate(body: Activation):
        return paper.activate(store, body.strategy_id, body.symbol)

    @app.post("/api/paper/{key}/advance")
    def advance(key: Key, body: Input):
        return paper.advance(store, key)

    app.state.simulation = simulation
    minute_service.register(app, simulation)
    app.state.routines = scheduled
    routines.register(app, scheduled)
    minute_strategies.register(app, store)
    minute_validation.register(app, store)
    app.state.viewpoints = decisions
    viewpoints.register(app, decisions)
    sources.register(app, decisions)
    analysis.register(app, chat)
    calendar_view.register(app, store)
    removals.register(app, decisions, panel)
    dashboard.register(app, chat)
    validation.register(app, store)
    lab.register(app, store)
    stock_research.register(app, store)
    watch.register(app, store)
    pools.register(app, store)
    reports.register(app, store, chat)
    theses.register(app, store)
    reviews.register(app, panel)
    task_reviews.register(app, panel)
    followup.register(app, chat)
    retrospectives.register(app, store)
    chains.register(app, store)
    events.register(app, store)
    app.state.scheduler = scheduler
    jobs.register(app, scheduler)
    models.register(app, chat, scheduler)
    dist = ROOT / "frontend/dist"
    if (dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=dist, html=True))
    return app
