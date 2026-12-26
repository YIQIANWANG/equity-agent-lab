"""Local model catalog. Only public model identifiers and numeric usage reach the UI."""
import asyncio
import hashlib
import json
import math
import os
import re
import shutil
import time
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import preset, runtime
from .dsh_home import legacy_home, project_home
from .store import Conflict, now

ROLES = ("chat", "stock", "strategy", "job")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Rates(Input):
    input_rate: Optional[float] = Field(default=None, ge=0, le=100000, allow_inf_nan=False)
    output_rate: Optional[float] = Field(default=None, ge=0, le=100000, allow_inf_nan=False)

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
    defaults: dict[Literal["chat", "stock", "strategy", "job"], str]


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
        return dict(id=self.id, mode=self.mode, provider=self.provider, model=self.model,
                    source=self.source, input_rate=self.spec.input_rate, output_rate=self.spec.output_rate)

    def runner(self, *, probe=False, review=False, agent_id=None, pool=None):
        run = partial(runtime.run, probe=probe, **({"review": True} if review else {}))
        if pool is not None:
            run = partial(run, pool=pool)
        if agent_id is not None:
            run = partial(run, agent_id=agent_id)
        if self.mode == "desktop":
            return partial(run, gpt=dict(id=self.model, contextWindow=self.spec.contextWindow,
                                         maxTokens=self.spec.maxTokens))
        return partial(run, route=(self.provider, self.model, self.home))


class Catalog:
    def __init__(self, store, *, local=False):
        self.store = store
        self.local = local
        self.routes = {}
        self.pin = self.market = None
        self.checked = {}
        self.testing = set()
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
        self.defaults = state.get("defaults") or dict.fromkeys(ROLES, builtin)
        if self.pin:
            for item in state.get("added", []):
                spec = GPT(**item)
                if spec.model == self.pin:
                    # A previously added GPT was promoted to the desktop pin.
                    pinned = self.routes[builtin]
                    if pinned.spec.input_rate is None:
                        pinned.spec = pinned.spec.model_copy(update=dict(input_rate=spec.input_rate,
                                                                         output_rate=spec.output_rate))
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
                    route.spec = route.spec.model_copy(update=dict(input_rate=spec.input_rate,
                                                                   output_rate=spec.output_rate))
                else:
                    self._register(spec, "file")
        except (ValueError, OSError, RecursionError):
            raise ValueError("本机模型清单无效，请核对字段、重复项和费率") from None

    def public(self):
        return dict(models=[r.public() for r in self.routes.values()], rev=self.rev,
                    defaults=self.defaults, disabled=self.disabled, desktop=self.pin is not None)

    def resolve(self, key):
        route = self.routes.get(key)
        if route is None:
            raise Conflict("模型未配置、已停用或已移除，请检查「模型与服务」并新建会话")
        return route

    def save(self, rev, routes, defaults):
        if self.rev != rev:
            raise Conflict("设置已经更新，请刷新页面")
        added = (self.store.find("settings", "models") or {}).get("added", [])
        if self.pin:
            added = [r for r in added if r["model"] == self.pin]
            added.extend(r.spec.model_dump() for r in routes.values() if r.source == "user")
        record = dict(defaults=defaults, added=added)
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


def measured(route, role, started, status, usage):
    counts = _usage_counts(usage)
    incoming, outgoing = counts["input_tokens"], counts["output_tokens"]
    cost, estimated = usage.get("cost_usd"), False
    if type(cost) not in (int, float) or not 0 <= cost <= 10**12 or not math.isfinite(cost):
        cost = None
    spec = route.spec
    if cost is None and incoming is not None and outgoing is not None and spec.input_rate is not None:
        cost = float((incoming * Decimal(str(spec.input_rate))
                      + outgoing * Decimal(str(spec.output_rate))) / 1000000)
        estimated = True
    return dict(provider=route.provider, model=route.model, role=role, at=now(), status=status,
                duration_ms=max(0, round((time.monotonic() - started) * 1000)),
                first_text_ms=_meter_count(usage.get("first_text_ms")),
                cost_usd=cost, estimated=estimated, **counts)


def record(catalog, route, role, started, status, usage, key):
    row = measured(route, role, started, status, usage)
    catalog.store.put("usage", key, row)
    if status != "cancelled":
        ok = status == "done"
        catalog.checked[route.id] = dict(ok=ok, at=row["at"], detail="响应成功" if ok else "调用失败，请核对路由、权限和网络")
    return row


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

    try:
        run = chat.run or route.runner(probe=True)
        await asyncio.wait_for(run("不要调用工具。请仅回复 " + marker, None, emit, deny), 60)
        if "".join(parts).strip() == marker:
            status = "done"
    except asyncio.CancelledError:
        status = "cancelled"
        raise
    except Exception:
        pass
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
        if set(body.defaults) != set(ROLES):
            raise ValueError("请为每个角色选择模型")
        for key in body.defaults.values():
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
        if any(r["model_id"] == body.id and r["status"] == "running" for r in catalog.store.all("viewpoints")):
            raise Conflict("该模型正在分析研究文档")
        if (any(r.get("model_id") == body.id and r["enabled"] for r in catalog.store.all("routines"))
                or any(r.get("model_id") == body.id and r["status"] == "running"
                       for r in catalog.store.all("routine_runs"))):
            raise Conflict("请先暂停使用该模型的自选任务并等待本次运行结束")
        if app.state.reviews.uses_model(body.id):
            raise Conflict("该模型正在执行投研评审")
        if body.id in catalog.defaults.values() or body.id in catalog.testing:
            raise Conflict("请先更换默认模型或等待测试结束")
        if any(j.get("model_id") == body.id for j in catalog.store.all("jobs")):
            raise Conflict("请先更换关联任务的模型")
        if any(r.get("model_id") == body.id and r["status"] == "running" for r in catalog.store.all("runs")):
            raise Conflict("该模型仍用于选股任务，请等待本次执行结束")
        if any(s["active"] and s["model_id"] == body.id
               for s in (chat.describe(row) for row in chat.store.all("sessions"))):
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
        metadata = ("provider", "model", "role", "at", "status", "duration_ms", "first_text_ms", "cost_usd", "estimated")
        return {"items": [dict({k: r[k] for k in metadata if k in r}, **_usage_counts(r)) for r in items]}

    @app.get("/api/health")
    async def health():
        from .service import service_status
        service = await asyncio.to_thread(service_status) if catalog.local else dict(
            state="unavailable", autostart=None, managed=False, detail="独立测试环境")
        return dict(backend=True, dsh=bool(shutil.which(os.environ.get("EAL_DSH_BIN", "dsh"))),
                    scheduler=bool(scheduler.timer and not scheduler.timer.done()), service=service,
                    market=catalog.market, models=catalog.checked.copy())

    @app.post("/api/health/market")
    async def market_probe(body: Input):
        from .stock_research import _quote
        try:
            result = await asyncio.to_thread(_quote, "600519.SH")
            ok = result["status"] in ("ok", "partial")
            detail = "双源行情校验通过" if result["status"] == "ok" else "单源或异时快照，需复核"
        except Exception:
            ok, detail = False, "未取得有效行情，请稍后复核"
        catalog.market = dict(ok=ok, at=now(), detail=detail, partial=ok and result["status"] == "partial")
        return catalog.market
