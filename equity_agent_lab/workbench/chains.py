"""Versioned industry maps. Traverse documented links, never infer new ones."""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict, deque
from datetime import date, datetime
from typing import Literal

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from ..backtest.data import fingerprint
from ..market import SHANGHAI, parse_symbol
from . import store as records
from .reports import check_research_text
from .store import Conflict
from .theses import Day, Key, get_thesis, visible_theses

MAX_DEPTH = 6
MAX_PATHS = 100


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Node(Input):
    kind: Literal["company", "stage"]
    name: str = Field(min_length=1, max_length=60)
    symbol: str = Field(default="", max_length=16)


class Relation(Input):
    upstream: Node
    downstream: Node
    mechanism: str = Field(min_length=1, max_length=400)
    source: str = Field(min_length=1, max_length=300)
    date: Day
    confidence: Literal["supported", "inferred", "unverified"]
    uncertainty: str = Field(min_length=1, max_length=300)
    thesis_id: Key | None = None


class Chain(Input):
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    previous_id: Key | None = None
    title: str = Field(min_length=1, max_length=80)
    scope: str = Field(min_length=1, max_length=300)
    relations: list[Relation] = Field(min_length=1, max_length=32)
    authorized: StrictBool


def _name(text):
    return " ".join(unicodedata.normalize("NFKC", text).split()).casefold()


def _ticker(text):
    if re.fullmatch(r"(?:sh|sz)?[0-9]{6}(?:\.(?:sh|sz))?", text, re.IGNORECASE):
        return parse_symbol(text).canonical
    return ""


def _validate(body, today):
    check_research_text(body.title, body.scope)
    names, codes, pairs = {}, {}, set()

    def identify(node):
        check_research_text(node.name)
        key = node.kind, _name(node.name)
        if node.kind == "stage":
            if node.symbol:
                raise ValueError("产业环节不能填写证券代码")
            return key
        if node.symbol:
            node.symbol = parse_symbol(node.symbol).canonical
            if codes.setdefault(node.symbol, key) != key:
                raise ValueError("同一证券代码请使用一致的公司名称")
        ticker = _ticker(key[1])
        if ticker and ticker != node.symbol:
            raise ValueError("请填写公司名称，并将证券代码填入代码栏")
        if names.setdefault(key, node.symbol) != node.symbol:
            raise ValueError("同一公司名称的证券代码不一致")
        return key

    for link in body.relations:
        check_research_text(link.mechanism, link.source, link.uncertainty)
        try:
            available = date.fromisoformat(link.date)
        except ValueError:
            raise ValueError("请核对证据可得日") from None
        if available > today:
            raise ValueError("证据可得日不能晚于上海今天")
        first, last = identify(link.upstream), identify(link.downstream)
        if first == last:
            raise ValueError("上下游不能是同一个节点")
        if (first, last) in pairs:
            raise ValueError("同一方向的关系请合并说明")
        pairs.add((first, last))
    if not names:
        raise ValueError("请至少关联一家公司")


def _key(series, version):
    return fingerprint(["chain", series, version])


def _public(row):
    data = {k: v for k, v in row.items() if k not in ("id", "rev", "digest")}
    if (row["rev"] != 1 or row["digest"] != fingerprint(data)
            or row["id"] != _key(data["series_id"], data["version"])):
        raise ValueError("产业链版本或指纹不一致")
    return dict(data, id=row["id"], digest=row["digest"])


def _visible(row, key, at):
    item = _public(row)
    if item["id"] != key or _local(item["updated"]) > at:
        raise ValueError("所选产业链版本不可用，请核对编号与系统时间")
    return item


def get_chain(store, key, at=None):
    return _visible(store.get("chains", key), key, at or _local(records.now()))


def _local(stamp):
    return datetime.fromisoformat(stamp).astimezone(SHANGHAI)


def _save(store, body):
    if not body.authorized:
        raise ValueError("请先核对产业链关系及证据")
    at = _local(records.now())
    _validate(body, at.date())
    previous = get_chain(store, body.previous_id, at) if body.previous_id else None
    if previous:
        series, version = previous["series_id"], previous["version"] + 1
    else:
        series, version = fingerprint(["chain-series", body.request_id]), 1
    key = _key(series, version)
    data = body.model_dump(exclude={"request_id", "authorized"})
    data.update(series_id=series, version=version)

    def confirmed(stamp):
        saved = _local(stamp)
        if saved < at or saved.date() != at.date() or (previous and _local(previous["updated"]) > saved):
            raise Conflict("保存时已跨日或系统时间变化，请核对日期")
        for ref in {r.thesis_id for r in body.relations if r.thesis_id}:
            if _local(get_thesis(store, ref)["updated"]) > saved:
                raise ValueError("引用论点在保存时尚不可见")
        values = dict(data, updated=stamp)
        return dict(values, digest=fingerprint(values))

    try:
        return _public(store.put("chains", key, confirmed))
    except Conflict:
        existing = store.find("chains", key)
        if existing is None:
            raise
        # A concurrent winner may have committed after this request began.
        saved = _visible(existing, key, _local(records.now()))
        if fingerprint(dict(data, updated=saved["updated"])) != saved["digest"]:
            raise Conflict("该产业链已有其他修订，请刷新后核对") from None
        return saved


def _versions(store, at):
    visible = [_public(r) for r in store.all("chains") if _local(r["updated"]) <= at]
    return sorted(visible, key=lambda r: (r["updated"], r["version"]), reverse=True)


def _paths(items, company):
    """Breadth first across maps, keeping a separate visited set for each branch."""
    check_research_text(company)
    name = _name(company)
    code = _ticker(name)
    edges = defaultdict(list)
    starts = {}
    for chain in items:
        key = chain["id"]
        for index, link in enumerate(chain["relations"]):
            nodes = []
            for end in ("upstream", "downstream"):
                node = link[end]
                identity = key, node["kind"], _name(node["name"])
                nodes.append(identity)
                if node["kind"] == "company" and (node["symbol"] == code if code else identity[2] == name):
                    starts[identity] = None
            up, down = nodes
            edges[up, "downstream"].append((down, index))
            edges[down, "upstream"].append((up, index))

    queue = deque((root, direction, {root}, []) for root in starts
                  for direction in ("upstream", "downstream"))
    paths = []
    truncated = False
    while queue:
        node, direction, seen, steps = queue.popleft()
        for neighbor, index in edges[node, direction]:
            if neighbor in seen:
                continue
            if len(paths) >= MAX_PATHS:
                return paths, True
            if len(steps) >= MAX_DEPTH:
                truncated = True
                break
            # Display every path in supply order, including upstream searches.
            route = [index, *steps] if direction == "upstream" else [*steps, index]
            paths.append({"chain_id": node[0], "direction": direction, "steps": route})
            queue.append((neighbor, direction, seen | {neighbor}, route))
    return paths, truncated


def register(app, store):
    @app.get("/api/chains")
    def versions():
        at = _local(records.now())
        options = [{k: r[k] for k in ("id", "title", "version")}
                   for r in visible_theses(store, at, at.date())]
        return {"today": at.date().isoformat(), "items": _versions(store, at), "theses": options}

    @app.post("/api/chains")
    def save(body: Chain):
        return _save(store, body)

    @app.get("/api/chains/paths")
    def paths(company: str = Query(min_length=1, max_length=60), version_id: Key | None = None):
        at = _local(records.now())
        if version_id is not None:
            items = [get_chain(store, version_id, at)]
        else:
            latest = {}
            for item in _versions(store, at):
                latest.setdefault(item["series_id"], item)
            items = latest.values()
        matches, truncated = _paths(items, company.strip())
        return {"company": company.strip(), "paths": matches, "truncated": truncated}
