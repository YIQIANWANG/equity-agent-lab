"""Explicitly locked strategy experiments, with one saved holdout per lock."""
from datetime import datetime
from threading import Lock
from typing import Literal, Optional
from weakref import WeakValueDictionary

from pydantic import Field, StrictBool

from ..backtest.data import fingerprint
from ..providers import read_json
from ..research import lab
from . import store as records
from .reports import check_research_text
from .store import Conflict
from .strategies import _public as public_strategy
from .theses import Day, Input, Key
from .validation import SAMPLES


class Draft(Input):
    source: Literal["sample", "online"]
    strategies: list[Key] = Field(min_length=1, max_length=12)
    train_end: Day
    end: Day
    benchmark: str
    extra_bps: int = Field(ge=1, le=500)
    plan: Optional[dict] = None


class Confirmation(Draft):
    preflight_id: Key
    authorized: StrictBool


class Run(Input):
    authorized: StrictBool


def _data(source):
    return read_json(SAMPLES / "research.json") if source == "sample" else None


def _check_source(config):
    universe = config.get("universe")
    if isinstance(universe, dict) and isinstance(universe.get("source"), str):
        check_research_text(universe["source"])


def _preview(store, body, at):
    if body.source == "sample":
        if "plan" in body.model_fields_set or body.benchmark != "000300.SH":
            raise ValueError("合成实验使用示例选股计划和沪深 300 指数")
        plan = read_json(SAMPLES / "screen.json", float)
    else:
        if body.plan is None:
            raise ValueError("在线实验需要历史选股计划")
        plan = body.plan
    _check_source(plan)
    candidates = []
    for key in body.strategies:
        # Only read an existing version. A preview must not seed or modify the catalog.
        row = store.get("strategies", key)
        spec = public_strategy(row)
        if spec["id"] != key or datetime.fromisoformat(row["updated"]) > at:
            raise ValueError("所选策略版本不可见，请核对编号与系统时间")
        check_research_text(spec["name"])
        _check_source(spec)
        candidates.append(spec)
    config = dict(source=body.source, strategies=candidates, plan=plan, benchmark=body.benchmark,
                  train_end=body.train_end, end=body.end, extra_bps=body.extra_bps)
    return lab.preflight(config, data=_data(body.source))


def _record(preview, locked_at, stamp, result):
    data = dict(preview=preview, locked_at=locked_at, updated=stamp, result=result)
    return dict(data, digest=fingerprint(data))


def _detail(row, key):
    data = {k: v for k, v in row.items() if k not in ("id", "rev", "digest")}
    if row["id"] != key or row.get("digest") != fingerprint(data):
        raise ValueError("实验编号或内容指纹不一致")
    preview, result = row["preview"], row["result"]
    if (preview["id"] != key or lab.preview_id(preview) != key
            or row["rev"] != (1 if result is None else 2)):
        raise ValueError("实验锁定内容与版本不一致")
    if not (datetime.fromisoformat(row["locked_at"]) <= datetime.fromisoformat(row["updated"])
            <= datetime.fromisoformat(records.now())):
        raise ValueError("实验记录尚不可见，请核对系统时间")
    return dict(preview, updated=row["locked_at"], result=result)


def _get(store, key):
    return _detail(store.get("lab", key), key)


def _lock(store, body):
    if not body.authorized:
        raise ValueError("请先确认锁定实验配置及样本外区间")
    at = datetime.fromisoformat(records.now())
    preview = _preview(store, body, at)
    key = preview["id"]
    if key != body.preflight_id:
        raise Conflict("实验配置或预检数据已变化，请重新预检")

    def confirmed(stamp):
        if datetime.fromisoformat(stamp) < at:
            raise Conflict("锁定时系统时间回退，请重新预检")
        return _record(preview, stamp, stamp, None)

    try:
        row = store.put("lab", key, confirmed)
    except Conflict:
        existing = store.find("lab", key)
        if existing is None:
            raise
        return _detail(existing, key)
    return _detail(row, key)


def _execute(store, key):
    detail = _get(store, key)
    if detail["result"] is not None:
        return detail
    preview = {k: v for k, v in detail.items() if k not in ("updated", "result")}
    earliest = max(datetime.fromisoformat(records.now()), datetime.fromisoformat(detail["updated"]))
    try:
        result = lab.run(preview, data=_data(preview["config"]["source"]))
    except lab.DriftError as exc:
        raise Conflict(str(exc)) from None

    def finished(stamp):
        # Recheck the immutable version inside the SQLite write transaction.
        locked = _get(store, key)
        if locked != detail or datetime.fromisoformat(stamp) < earliest:
            raise Conflict("实验记录或系统时间已变化，未保存结果")
        return _record(preview, detail["updated"], stamp, result)

    return _detail(store.put("lab", key, finished, rev=1), key)


def lab_context(store, key):
    detail = _get(store, key)
    if detail["result"] is None:
        raise ValueError("请先完成实验再发起讨论")
    config = detail["config"]
    summary = {k: config[k] for k in ("source", "benchmark", "train_end", "end", "extra_bps")}
    summary["as_of"] = config["plan"]["as_of"]
    for field in ("train_start", "test_start", "train_sessions", "test_sessions", "result"):
        summary[field] = detail[field]
    title = "合成实验" if config["source"] == "sample" else "策略实验"
    return f'{title} · {key[:8]} · {config["end"]}', summary


def register(app, store):
    # The server's lifespan lock admits a single process. Serialize only requests
    # for the same experiment, without keeping a database lock during data access.
    gates, guard = WeakValueDictionary(), Lock()

    @app.post("/api/lab/preflight")
    def preflight(body: Draft):
        return _preview(store, body, datetime.fromisoformat(records.now()))

    @app.post("/api/lab/lock")
    def lock(body: Confirmation):
        return _lock(store, body)

    @app.get("/api/lab")
    def experiments():
        items = []
        for row in store.all("lab"):
            detail = _detail(row, row["id"])
            info = {k: detail["config"][k] for k in ("source", "benchmark", "train_end", "end", "extra_bps")}
            items.append(dict(info, id=detail["id"], updated=detail["updated"],
                              completed=detail["result"] is not None))
        return sorted(items, key=lambda item: item["updated"], reverse=True)

    @app.get("/api/lab/{key}")
    def detail(key: Key):
        return _get(store, key)

    @app.post("/api/lab/{key}/run")
    def run(key: Key, body: Run):
        if not body.authorized:
            raise ValueError("请明确授权执行并保存本次实验")
        with guard:
            gate = gates.setdefault(key, Lock())
        with gate:
            return _execute(store, key)
