"""Local model catalog. Only public model identifiers and numeric usage reach the UI."""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import shutil
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from functools import partial
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import agents, preset, runtime
from .dsh_home import legacy_home, project_home
from .external import ProviderFailure, private_result
from .store import Conflict, now


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Rates(Input):
    input_rate: float | None = Field(default=None, ge=0, le=100000, allow_inf_nan=False)
    output_rate: float | None = Field(default=None, ge=0, le=100000, allow_inf_nan=False)

    @model_validator(mode="after")
    def paired(self):
        if (self.input_rate is None) != (self.output_rate is None):
            raise ValueError("请同时提供输入与输出单价")
        return self


class FileModel(Rates):
    provider: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
    model: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:+-]{0,95}(/[a-zA-Z0-9][a-zA-Z0-9._:+-]{0,95})?$")

    @model_validator(mode="after")
    def public_ids(self):
        if any(re.search(r"(?i)(^|/)(sk-|gh[pousr]_|github_pat_|bearer|eyJ)", key)
               for key in (self.provider, self.model)):
            raise ValueError("只接受公开模型和提供方名称")
        return self


class GPT(Rates):
    model: str = Field(pattern=r"^gpt-[a-z0-9._-]{1,60}$")
    contextWindow: int = Field(gt=0, le=10000000)
    maxTokens: int = Field(gt=0, le=10000000)

    @model_validator(mode="after")
    def limits(self):
        if self.maxTokens > self.contextWindow:
            raise ValueError("输出上限超过上下文")
        return self


class Add(GPT):
    rev: int = Field(ge=0)


class Selection(Input):
    id: str = Field(pattern="^[0-9a-f]{32}$")


class Remove(Selection):
    rev: int = Field(ge=0)


class Defaults(Input):
    rev: int = Field(ge=0)
    defaults: dict[str, str | None]


def _agent_defaults(saved, builtin):
    """Read old preferences without rewriting the database or existing bindings."""
    root = agents.DEFAULT_AGENT
    children = agents.catalog()[root]["children"]
    if not saved:
        return {root: builtin, **dict.fromkeys(children)}
    if root in saved:
        return {name: saved.get(name) for name in [root, *children]}
    # Preserve intentional differences. Old jobs already carry their own model.
    main = saved.get("chat")
    result = {root: main, **dict.fromkeys(children)}
    for role, agent_id in (("stock", "equity-research"), ("strategy", "strategy-research")):
        if agent_id in children and saved.get(role) != main:
            result[agent_id] = saved.get(role)
    return result


class Route:
    def __init__(self, spec, source, home, *, identity_home=None):
        self.spec = spec
        self.source = source
        self.home = home
        self.mode = "desktop" if isinstance(spec, GPT) else "dsh"
        self.provider = "openai" if self.mode == "desktop" else spec.provider
        self.model = spec.model
        identity = [self.mode, self.provider, self.model, str(identity_home or home)]
        self.id = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:32]

    def public(self):
        return {"id": self.id, "mode": self.mode, "provider": self.provider, "model": self.model,
                "source": self.source, "input_rate": self.spec.input_rate, "output_rate": self.spec.output_rate}

    def runner(self, *, probe=False, review=False, agent_id=None, pool=None):
        run = partial(runtime.run, probe=probe, **({"review": True} if review else {}))
        if pool is not None:
            run = partial(run, pool=pool)
        if agent_id is not None:
            run = partial(run, agent_id=agent_id)
        if self.mode == "desktop":
            return partial(run, gpt={"id": self.model, "contextWindow": self.spec.contextWindow,
                                     "maxTokens": self.spec.maxTokens})
        return partial(run, route=(self.provider, self.model, self.home))


class Catalog:
    def __init__(self, store, *, local=False):
        self.store = store
        self.local = local
        self.routes = {}
        self.pin = self.market = None
        self.checked = {}
        self.testing = set()
        self.writers = Counter()
        flag = os.environ.get("EAL_DSH_ENABLED") if local else None
        self.disabled = flag not in (None, "1")
        self.home = project_home(store.root)
        # Keep M15 model IDs stable for existing sessions, jobs and preferences.
        self.identity_home = legacy_home()
        state = store.find("settings", "models") or {}
        self.rev = state.get("rev", 0)
        if not self.disabled:
            self._load(flag)
        builtin = next((r.id for r in self.routes.values() if r.source == "builtin"), None)
        self.defaults = _agent_defaults(state.get("defaults"), builtin)
        if self.pin:
            for item in state.get("added", []):
                spec = GPT(**item)
                if spec.model == self.pin:
                    # A previously added GPT was promoted to the desktop pin.
                    pinned = self.routes[builtin]
                    if pinned.spec.input_rate is None:
                        pinned.spec = pinned.spec.model_copy(update={"input_rate": spec.input_rate,
                                                                     "output_rate": spec.output_rate})
                else:
                    self._register(spec, "user")

    def _register(self, spec, source):
        route = Route(spec, source, self.home, identity_home=self.identity_home)
        if route.id in self.routes:
            raise ValueError("模型已存在")
        self.routes[route.id] = route

    def _load(self, flag):
        if flag == "1":
            self.home = Path(os.getenv("EAL_DSH_HOME", ""))
            self.identity_home = self.home
            if not self.home.is_absolute() or self.home.is_symlink() or not self.home.is_dir():
                self.disabled = True
                return
            try:
                self._register(FileModel(provider=os.getenv("EAL_DSH_PROVIDER", ""),
                                         model=os.getenv("EAL_DSH_MODEL", "")), "builtin")
            except ValueError:
                self.disabled = True
                return
        else:
            gpt = preset.desktop_gpt(self.store.root)
            if gpt:
                self.pin = gpt["id"]
                self._register(GPT(model=self.pin, contextWindow=gpt["contextWindow"],
                                   maxTokens=gpt["maxTokens"]), "builtin")

        path = self.store.root / "data/models.json"
        if not path.exists() and not path.is_symlink():
            return
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
                raise ValueError
            rows = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(rows, list) or len(rows) > 100:
                raise ValueError
            for row in rows:
                spec = FileModel.model_validate(row)
                # A price entry for the existing route never changes its credential source.
                matches = [r for r in self.routes.values()
                           if (r.provider, r.model) == (spec.provider, spec.model)]
                if matches:
                    route, = matches
                    if route.source != "builtin" or route.spec.input_rate is not None or spec.input_rate is None:
                        raise ValueError
                    route.spec = route.spec.model_copy(update={"input_rate": spec.input_rate,
                                                               "output_rate": spec.output_rate})
                else:
                    self._register(spec, "file")
        except (ValueError, OSError, RecursionError):
            raise ValueError("本机模型清单无效，请核对字段、重复项和费率") from None

    def public(self):
        return {"models": [r.public() for r in self.routes.values()], "rev": self.rev,
                "defaults": self.defaults, "disabled": self.disabled, "desktop": self.pin is not None}

    def model_for(self, agent_id=agents.DEFAULT_AGENT):
        """Return the configured ID for a new task. Callers validate it with resolve."""
        if agent_id not in self.defaults:
            raise ValueError("研究角色不可用")
        key = self.defaults[agent_id]
        return self.defaults[agents.DEFAULT_AGENT] if key is None else key

    def resolve(self, key):
        route = self.routes.get(key)
        if route is None:
            raise Conflict("模型未配置、已停用或已移除，请检查「模型与服务」并新建会话")
        return route

    @contextmanager
    def hold_writer(self, model_id):
        """Allow concurrent notes on one route, protecting it until the last call finishes."""
        self.writers[model_id] += 1
        try:
            yield
        finally:
            self.writers[model_id] -= 1
            if not self.writers[model_id]:
                del self.writers[model_id]

    def save(self, rev, routes, defaults):
        if self.rev != rev:
            raise Conflict("设置已经更新，请刷新页面")
        added = (self.store.find("settings", "models") or {}).get("added", [])
        if self.pin:
            added = [r for r in added if r["model"] == self.pin]
            added.extend(r.spec.model_dump() for r in routes.values() if r.source == "user")
        record = {"defaults": defaults, "added": added}
        stored = self.store.put("settings", "models", record, rev)
        self.rev, self.routes, self.defaults = stored["rev"], routes, defaults
        return {"rev": self.rev}


def _meter_count(value):
    return value if type(value) is int and 0 <= value <= 10**12 else None


def _usage_counts(usage):
    # Never forward an entire SDK event into the event stream or local history.
    attempts = []
    rows = usage.get("attempts")
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            status = row.get("status")
            attempts.append(dict(runtime.token_counts(row, limit=10**12),
                                 step=_meter_count(row.get("step")), retry=_meter_count(row.get("retry")),
                                 status=status if status in ("done", "failed") else "unknown"))
    return dict(runtime.token_counts(usage, limit=10**12), attempts=attempts)


@dataclass
class Invocation:
    """One executor, potentially with multiple attempts and cumulative SDK updates."""
    route: Route
    agent_id: str
    phase: str
    usage: dict = field(default_factory=dict)
    status: str = "error"

    def summary(self):
        counts = _usage_counts(self.usage)
        cost, estimated = _price(self.route, self.usage, counts)
        return dict(agent_id=self.agent_id, phase=self.phase, status=self.status,
                    provider=self.route.provider, model=self.route.model,
                    cost_usd=cost, estimated=estimated, **counts)


def _price(route, usage, counts):
    incoming, outgoing = counts["input_tokens"], counts["output_tokens"]
    cost, estimated = usage.get("cost_usd"), False
    if type(cost) not in (int, float) or not 0 <= cost <= 10**12 or not math.isfinite(cost):
        cost = None
    spec = route.spec
    if cost is None and incoming is not None and outgoing is not None and spec.input_rate is not None:
        cost = float((incoming * Decimal(str(spec.input_rate))
                      + outgoing * Decimal(str(spec.output_rate))) / 1000000)
        estimated = True
    return cost, estimated


def measured(route, role, started, status, usage, *, breakdown=None):
    if breakdown:
        # Sum prices after applying the individual rates. Never reprice an
        # incomplete total at the answering model's rate.
        combined = runtime.combined_usage(breakdown)
        counts = _usage_counts(combined)
        cost = combined["cost_usd"]
        estimated = cost is not None and any(part["estimated"] for part in breakdown)
        counts["breakdown"] = breakdown
    else:
        counts = _usage_counts(usage)
        cost, estimated = _price(route, usage, counts)
    return dict(provider=route.provider, model=route.model, role=role, at=now(), status=status,
                duration_ms=max(0, round((time.monotonic() - started) * 1000)),
                first_text_ms=_meter_count(usage.get("first_text_ms")),
                cost_usd=cost, estimated=estimated, **counts)


def record(catalog, route, role, started, status, usage, key, *, calls=None):
    breakdown = [call.summary() for call in calls] if calls else None
    if calls:
        route = calls[-1].route
    row = measured(route, role, started, status, usage, breakdown=breakdown)
    catalog.store.put("usage", key, row)
    results = [(c.route.id, c.status) for c in calls] if calls else [(route.id, status)]
    for route_id, result in results:
        if result != "cancelled":
            ok = result == "done"
            catalog.checked[route_id] = {"ok": ok, "at": row["at"],
                                         "detail": "响应成功" if ok else "调用失败，请核对路由、权限和网络"}
    return row


def _public_usage(row):
    fields = ("provider", "model", "status", "cost_usd", "estimated")
    metadata = (*fields, "role", "at", "duration_ms", "first_text_ms")
    result = dict({k: row[k] for k in metadata if k in row}, **_usage_counts(row))
    if isinstance(row.get("breakdown"), list):
        detail = (*fields, "agent_id", "phase")
        result["breakdown"] = [dict({k: p[k] for k in detail if k in p}, **_usage_counts(p))
                               for p in row["breakdown"] if isinstance(p, dict)]
    return result


async def probe(chat, route):
    catalog = chat.catalog
    if route.id in catalog.testing:
        raise Conflict("该模型正在测试")
    catalog.testing.add(route.id)
    usage, parts = {}, []
    started, status = time.monotonic(), "error"
    marker = "EAL_" + uuid4().hex[:8]

    def emit(kind, data):
        if kind == "usage":
            usage.update(data)
        elif kind == "delta":
            parts.append(data)

    async def deny(_):
        return False

    async def invoke():
        run = chat.run or route.runner(probe=True)
        await asyncio.wait_for(run("不要调用工具。请仅回复 " + marker, None, emit, deny), 60)
        return "".join(parts).strip() == marker

    try:
        if await private_result(invoke()):
            status = "done"
    except asyncio.CancelledError:
        status = "cancelled"
        raise
    except (ProviderFailure, TimeoutError):
        status = "error"
    finally:
        catalog.testing.discard(route.id)
        record(catalog, route, "test", started, status, usage, uuid4().hex)
    return catalog.checked[route.id]


def register(app, chat, scheduler):
    catalog = chat.catalog

    @app.get("/api/models")
    async def models():
        return catalog.public()

    @app.post("/api/models/defaults")
    async def defaults(body: Defaults):
        if body.defaults.keys() != catalog.defaults.keys():
            raise ValueError("请核对投研助手和专业子 Agent 的模型设置")
        if body.defaults[agents.DEFAULT_AGENT] is None:
            raise ValueError("请为投研助手选择模型")
        for key in body.defaults.values():
            if key is not None:
                catalog.resolve(key)
        return catalog.save(body.rev, catalog.routes, body.defaults)

    @app.post("/api/models/add")
    async def add(body: Add):
        if not catalog.pin:
            raise Conflict("需要先在本机绑定桌面 GPT")
        route = Route(GPT(**body.model_dump(exclude={"rev"})), "user", catalog.home, identity_home=catalog.identity_home)
        if any((r.provider, r.model) == (route.provider, route.model) for r in catalog.routes.values()):
            raise Conflict("已存在相同的提供方与型号")
        if len(catalog.routes) >= 100:
            raise ValueError("模型清单已满")
        return catalog.save(body.rev, {**catalog.routes, route.id: route}, catalog.defaults)

    @app.post("/api/models/remove")
    async def remove(body: Remove):
        route = catalog.resolve(body.id)
        if route.source != "user":
            raise ValueError("请在本机配置中维护该模型")
        if body.id in catalog.writers:
            raise Conflict("该模型正在整理研究文档或生成简评，请等待完成")
        if any(r["model_id"] == body.id and r["status"] == "running" for r in catalog.store.all("viewpoints")):
            raise Conflict("该模型正在分析研究文档")
        if (any(r.get("model_id") == body.id and r["enabled"] for r in catalog.store.all("routines"))
                or any(r.get("model_id") == body.id and r["status"] == "running"
                       for r in catalog.store.all("routine_runs"))):
            raise Conflict("请先暂停使用该模型的自选任务并等待本次运行结束")
        if app.state.reviews.uses_model(body.id):
            raise Conflict("该模型正在执行投研评审")
        if body.id in catalog.defaults.values() or body.id in catalog.testing:
            raise Conflict("请先更换 Agent 绑定的模型或等待测试结束")
        if any(j.get("model_id") == body.id for j in catalog.store.all("jobs")):
            raise Conflict("请先更换关联任务的模型")
        if any(r.get("model_id") == body.id and r["status"] == "running" for r in catalog.store.all("runs")):
            raise Conflict("该模型仍用于选股任务，请等待本次执行结束")
        if any((row.get("model_id") == body.id or body.id in row.get("agent_models", {}).values())
               and chat.describe(row)["active"] for row in chat.store.all("sessions")):
            raise Conflict("该模型仍在使用中")
        return catalog.save(body.rev, {k: v for k, v in catalog.routes.items() if k != body.id},
                            catalog.defaults)

    @app.post("/api/models/test")
    async def test(body: Selection):
        return await probe(chat, catalog.resolve(body.id))

    @app.get("/api/usage")
    def usage():
        items = catalog.store.all("usage", limit=100)
        # Recover missing cache totals in older rows on read, never rewrite the ledger.
        return {"items": [_public_usage(r) for r in items]}

    @app.get("/api/health")
    async def health():
        from .service import service_status
        service = await asyncio.to_thread(service_status) if catalog.local else {
            "state": "unavailable", "autostart": None, "managed": False, "detail": "独立测试环境"}
        schedulers = {
            "jobs": scheduler.poll_status(),
            "routines": app.state.routines.poll_status(),
            "viewpoints": app.state.viewpoints.poll_status(),
            "simulation": app.state.simulation.poll_status(),
        }
        return {"backend": True, "dsh": bool(shutil.which(os.environ.get("EAL_DSH_BIN", "dsh"))),
                "scheduler": all(info["state"] == "running" for info in schedulers.values()),
                "schedulers": schedulers, "service": service,
                "market": catalog.market, "models": catalog.checked.copy()}

    @app.post("/api/health/market")
    async def market_probe(body: Input):
        from .stock_research import _quote
        try:
            result = await private_result(asyncio.to_thread(_quote, "600519.SH"))
            ok = result["status"] in ("ok", "partial")
            detail = "双源行情校验通过" if result["status"] == "ok" else "单源或异时快照，需复核"
        except (ProviderFailure, TimeoutError, TypeError, LookupError):
            ok, detail = False, "未取得有效行情，请稍后复核"
        catalog.market = {"ok": ok, "at": now(), "detail": detail, "partial": ok and result["status"] == "partial"}
        return catalog.market
