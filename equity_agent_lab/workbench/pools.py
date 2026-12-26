"""Point-in-time research candidates and version-specific strategy observations."""
from __future__ import annotations

import re
from datetime import datetime, time
from typing import Literal

from pydantic import Field, StrictBool

from ..backtest import parse_strategy
from ..backtest.data import fingerprint
from ..market import SHANGHAI, parse_symbol
from . import pool_links
from . import store as records
from .reports import check_research_text
from .store import Conflict
from .strategies import _public as public_strategy
from .theses import Input, Key, Note, _day, _local


class Enter(Input):
    pool: Literal["research", "strategy"]
    symbol: str = Field(min_length=1, max_length=16)
    strategy_id: Key | None = None
    reason: Note | None = None
    trigger: Note | None = None
    invalid_if: Note
    source: str = Field(min_length=1, max_length=300)
    previous_id: Key | None = None
    authorized: StrictBool


class Close(Input):
    action: Literal["remove", "invalidate"]
    reason: Note
    authorized: StrictBool


class Link(Input):
    kind: Literal["record", "lab", "paper"]
    id: Key
    authorized: StrictBool


def _cutoff(value, now):
    if value is None:
        return now
    if len(value) == 10:
        day = _day(value)
        if day == now.date():
            return now
        at = datetime.combine(day, time.max, SHANGHAI)
    else:
        try:
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,6})?)?", value):
                raise ValueError
            if "." in value:
                # Python 3.9 accepts only three or six fractional digits.
                stamp, fraction = value.split(".")
                value = stamp + "." + fraction.ljust(6, "0")
            at = datetime.fromisoformat(value).replace(tzinfo=SHANGHAI)
        except ValueError:
            raise ValueError("请填写有效的上海本地日期和时间") from None
    if at > now:
        raise ValueError("回看时点不能晚于上海当前时间")
    return at


def _entry_key(pool, symbol, strategy_id, previous):
    # The first entry and each successor have just one slot, even under concurrent requests.
    return fingerprint(["pool", pool, symbol, strategy_id, previous])


def _checked(kind, row, key):
    data = {k: v for k, v in row.items() if k not in ("id", "rev", "digest")}
    if (row["rev"] != 1 or row["id"] != key
            or row.get("digest") != fingerprint([kind, key, data])):
        raise ValueError("入池记录或关联指纹不一致")
    return data


def _snapshot(store, at, *, writing=False):
    raw = store.snapshot("pools", "pool_closures", "pool_links")

    def visible(kind):
        for row in raw[kind]:
            data = _checked(kind, row, row["id"])
            if _local(data["updated"]) > at:
                if writing:
                    raise Conflict("存在稍后保存的记录，请核对系统时间")
                continue
            data.pop("request_sha256")
            yield row["id"], data

    items = {}
    for key, data in visible("pools"):
        items[key] = dict(data, id=key, entered_at=data["updated"], closed=None, links=[])
        del items[key]["updated"]
    for key, end in visible("pool_closures"):
        if key not in items or _local(end["updated"]) < _local(items[key]["entered_at"]):
            raise ValueError("结束记录与入池时间不一致")
        items[key]["closed"] = end
    for _, link in visible("pool_links"):
        item = items.get(link.pop("entry_id"))
        linked = _local(link["updated"])
        if (not item or linked < _local(item["entered_at"])
                or item["closed"] and linked > _local(item["closed"]["updated"])):
            raise ValueError("关联时间超出入池区间")
        link["id"] = link.pop("target_id")
        item["links"].append(link)
    for item in items.values():
        if item["previous_id"]:
            previous = items.get(item["previous_id"])
            if (not previous or not previous["closed"] or previous["version"] + 1 != item["version"]
                    or _local(previous["closed"]["updated"]) > _local(item["entered_at"])):
                raise ValueError("入池轮次或先后顺序不一致")
        item["links"].sort(key=lambda link: (link["updated"], link["kind"], link["id"]), reverse=True)
    return items


def _require(items, key, *, active=False):
    item = items.get(key)
    if not item:
        raise ValueError("找不到可见的入池记录")
    if active and item["closed"]:
        raise Conflict("本轮已结束，请刷新后核对最新记录")
    return item


def _public(item):
    return {k: v for k, v in item.items() if k != "strategy_sha256"}


def _current(store, key):
    return _require(_snapshot(store, _local(records.now())), key)


def _append(store, kind, key, entry_id, body, build):
    if not body.authorized:
        raise ValueError("请先核对并确认本次操作")
    request = fingerprint(body.model_dump(exclude={"authorized"}))
    started = _local(records.now())

    def confirmed(stamp):
        at = _local(stamp)
        if at < started:
            raise Conflict("操作期间系统时间回退，请重新核对")
        items = _snapshot(store, at, writing=True)
        values = build(items, at)
        data = dict(values, updated=stamp, request_sha256=request)
        return dict(data, digest=fingerprint([kind, key, data]))

    try:
        store.put(kind, key, confirmed)
        created = True
    except Conflict:
        # A retry after a later closure or re-entry still refers to its original round.
        row = store.find(kind, key)
        if not row or _local(row["updated"]) > _local(records.now()):
            raise
        if _checked(kind, row, key)["request_sha256"] != request:
            raise Conflict("本轮已有不同记录，请刷新后核对") from None
        created = False
    return {"created": created, "item": _public(_current(store, entry_id))}


def _enter(store, body):
    body.symbol = parse_symbol(body.symbol).canonical
    if body.pool == "research":
        if not body.reason or body.trigger or body.strategy_id:
            raise ValueError("研究候选池须填写研究价值，不接受策略或触发条件")
    elif not body.strategy_id or not body.trigger or body.reason:
        raise ValueError("策略观察池须指定策略版本和触发条件，不接受研究价值字段")
    check_research_text(body.reason or body.trigger, body.invalid_if, body.source)
    key = _entry_key(body.pool, body.symbol, body.strategy_id, body.previous_id)

    def build(items, at):
        version = 1
        if body.previous_id:
            prior = _require(items, body.previous_id)
            prior_id = (prior["strategy"] or {}).get("id")
            if (prior["pool"], prior["symbol"], prior_id) != (body.pool, body.symbol, body.strategy_id):
                raise Conflict("重新入池须沿用同一池、股票和策略版本")
            if not prior["closed"]:
                raise Conflict("该项仍在池中")
            version = prior["version"] + 1
        ref = digest = None
        if body.strategy_id:
            row = store.get("strategies", body.strategy_id)
            spec = public_strategy(row)
            if spec["id"] != body.strategy_id or _local(row["updated"]) > at:
                raise ValueError("该策略版本在入池时不可用")
            check_research_text(spec["name"])
            parse_strategy(row["definition"]).check_universe(body.symbol, at.date().isoformat())
            ref = {k: spec[k] for k in ("id", "name", "version")}
            digest = fingerprint(spec)
        return dict(body.model_dump(exclude={"authorized", "strategy_id"}), strategy=ref,
                    strategy_sha256=digest, version=version)

    return _append(store, "pools", key, key, body, build)


def pool_context(store, key):
    item = _current(store, key)
    title = "策略观察" if item["strategy"] else "研究候选"
    return f'{item["symbol"]} · {title} · 第 {item["version"]} 轮入池', {
        k: v for k, v in _public(item).items() if k not in ("links", "closed")}


def register(app, store):
    @app.get("/api/pools")
    def pools(as_of: str | None = None):
        now = _local(records.now())
        at = _cutoff(as_of, now)
        rows = [_public(item) for item in _snapshot(store, at).values()]
        rows.sort(key=lambda row: (row["entered_at"], row["version"], row["id"]), reverse=True)
        return {"now": now.isoformat(), "as_of": at.isoformat(), "items": rows}

    @app.get("/api/pools/{key}")
    def detail(key: Key):
        return _public(_current(store, key))

    @app.post("/api/pools")
    def enter(body: Enter):
        return _enter(store, body)

    @app.post("/api/pools/{key}/close")
    def close(key: Key, body: Close):
        check_research_text(body.reason)

        def build(items, at):
            _require(items, key, active=True)
            return {"action": body.action, "reason": body.reason}

        return _append(store, "pool_closures", key, key, body, build)

    @app.get("/api/pools/{key}/options")
    def options(key: Key):
        at = _local(records.now())
        entry = _require(_snapshot(store, at), key, active=True)
        linked = {(link["kind"], link["id"]) for link in entry["links"]}
        return [ref for ref in pool_links.options(store, entry, at) if (ref["kind"], ref["id"]) not in linked]

    @app.post("/api/pools/{key}/links")
    def link(key: Key, body: Link):
        ref = fingerprint(["pool-link", key, body.kind, body.id])

        def build(items, at):
            entry = _require(items, key, active=True)
            if any((r["kind"], r["id"]) == (body.kind, body.id) for r in entry["links"]):
                raise Conflict("已经关联该成果")
            target = pool_links.resolve_link(store, entry, body.kind, body.id, at)
            if (target["kind"], target["id"]) != (body.kind, body.id):
                raise ValueError("关联目标编号不一致")
            check_research_text(target["label"])
            return {"entry_id": key, "kind": body.kind, "target_id": body.id,
                    "label": target["label"], "synthetic": target["synthetic"]}

        return _append(store, "pool_links", ref, key, body, build)
