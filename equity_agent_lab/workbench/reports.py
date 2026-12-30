"""Immutable research documents and authorized excerpts, with a separate trash index."""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .. import market
from ..backtest.data import fingerprint
from .store import Conflict

Key = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
MAX_DOCUMENT_CHARS = 30000
_PRIVATE = re.compile(r"(?i)(?:/Users/|/home/|/root/|~/|file://|[a-z]:\\Users\\)")
_SECRET = re.compile(
    r"(?i)(?<![a-z0-9])(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA)[a-z0-9_-]{6,}"
    r"|-----BEGIN [^-]*PRIVATE KEY|bearer\s+\S+|://[^/\s]+:[^/\s]+@"
    r"|(?:api[ _-]?key|access[ _-]?key|token|secret|password|authorization|cookie|密钥|令牌|密码)"
    r"""["'\s]*(?:[:=]|为|是)\s*\S+|eyJ[\w-]+\.[\w-]+\.[\w-]+"""
)
_RAW = re.compile(
    r"(?i)[{}\t]|```|~~~|<\s*/?\w+[^>]*>|\[\s*(?:[\d\[\"-]+\s*,|\[)"
    r"|(?:[+-]?\d+(?:\.\d+)?\s*[,|;]\s*){3}\d"
    r"|(?:open|high|low|close|price|change_pct|volume_lots|quote_time|tool_result|tool_call)\s*[:=]"
    r"|(?:日期|交易日|时间|代码|date|time|symbol)\s*[,|;]\s*"
    r"(?:开盘|收盘|最高|最低|成交|价格|现价|涨跌|open|close|high|low|price|volume|change_pct)"
)
_DATED_VALUE = re.compile(
    r"(?m)^[ |]*[0-9]{4}[-/.年][0-9]{1,2}[-/.月][0-9]{1,2}日?[ ]*(?:[,|;、]| )[ ]*[+-]?[0-9]"
)


class Archive(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    session_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    turn: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    title: str = Field(min_length=1, max_length=160)
    excerpt: str = Field(min_length=1, max_length=4000)
    evidence_date: str
    source: str = Field(min_length=1, max_length=500)
    authorized: StrictBool
    previous_id: Key | None = None


class Relation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    from_name: str = Field(min_length=1, max_length=20)
    to_name: str = Field(min_length=1, max_length=20)
    relation: str = Field(min_length=1, max_length=80)
    evidence: str = Field(min_length=2, max_length=120)
    inferred: bool


class Graph(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    edges: list[Relation] = Field(min_length=1, max_length=10)


class _Document(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    title: str = Field(min_length=1, max_length=160)
    excerpt: str = Field(min_length=1, max_length=MAX_DOCUMENT_CHARS)
    summary: str = Field(min_length=1, max_length=2000)
    source: str = Field(min_length=1, max_length=500)
    evidence_date: str
    symbol: str | None = None
    graph: Graph | None = None


class Status(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    deleted: StrictBool


class TrashSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    ids: list[Key] = Field(min_length=1)


class Purge(TrashSelection):
    approval: Key
    confirmed: StrictBool


def _key(series, version):
    # All competing edits of the same predecessor occupy the same SQLite key.
    return fingerprint(["report", series, version])


def _public(row):
    data = {k: v for k, v in row.items() if k not in ("rev", "id", "updated", "digest")}
    if (row["rev"] != 1 or row["digest"] != fingerprint(data)
            or row["id"] != _key(data["series_id"], data["version"])):
        raise ValueError("报告版本或指纹不一致")
    return dict(data, id=row["id"], updated=row["updated"], digest=row["digest"])


def get_report(store, key):
    row = _public(store.get("reports", key))
    if row["id"] != key:
        raise ValueError("报告编号不一致")
    return row


def get_active_report(store, key):
    status = store.find("report_status", key) or {}
    if status.get("purged"):
        raise Conflict("此文档已彻底删除，请重新发起研究")
    if status.get("deleted"):
        raise Conflict("报告已移至回收站，请先恢复")
    return get_report(store, key)


def _check_unused(store, key):
    # A retry must never resurrect a deleted immutable version at the same ID.
    if (store.find("report_status", key) or {}).get("purged"):
        raise Conflict("此文档已彻底删除，请重新发起研究")


def has_private_path(value):
    """Check original strings before JSON or repr can escape path separators."""
    if isinstance(value, dict):
        return any(has_private_path(k) or has_private_path(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(has_private_path(item) for item in value)
    return isinstance(value, str) and bool(_PRIVATE.search(unicodedata.normalize("NFKC", value)))


def check_research_text(*values):
    """Keep credentials, code and recognizable raw series out of saved conclusions."""
    for value in values:
        text = unicodedata.normalize("NFKC", value)
        table = re.sub(r"""[*`"']""", "", text)
        if (not text.strip() or _PRIVATE.search(text) or _SECRET.search(text) or _RAW.search(text) or _RAW.search(table)
                or len(_DATED_VALUE.findall(table)) >= 2
                or any(unicodedata.category(c) in ("Cc", "Cf") and c not in "\n\r" for c in text)):
            raise ValueError("仅允许结论和证据定位，请移除私人路径、凭据、代码及原始数据")


def create_document(store, *, request_id, title, excerpt, summary, source, evidence_date,
                    symbol=None, graph=None):
    """Only called by validated research flows, never directly with browser-supplied text."""
    if not isinstance(request_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", request_id):
        raise ValueError("无效的文档请求编号")
    document = _Document(title=title, excerpt=excerpt, summary=summary, source=source,
                         evidence_date=evidence_date, symbol=symbol, graph=graph)
    market._day(evidence_date)
    check_research_text(title, excerpt, summary, source)
    if document.graph:
        seen = set()
        for edge in document.graph.edges:
            check_research_text(edge.from_name, edge.to_name, edge.relation, edge.evidence)
            pair = (edge.from_name, edge.to_name)
            if edge.from_name == edge.to_name or pair in seen:
                raise ValueError("图中存在重复或自指的关系")
            seen.add(pair)
    if symbol is not None:
        document.symbol = market.parse_symbol(symbol).canonical
    series = fingerprint(["document", request_id])
    key = _key(series, 1)
    data = dict(document.model_dump(), series_id=series, version=1, previous_id=None,
                session_id=None, turn=None, context=None)
    digest = fingerprint(data)

    def save(_):
        _check_unused(store, key)
        return dict(data, digest=digest)

    try:
        return _public(store.put("reports", key, save))
    except Conflict:
        row = get_active_report(store, key)
        if row["digest"] != digest:
            raise Conflict("此请求已生成不同文档，请刷新后核对") from None
        return row


def _archive(store, chat, request):
    if not request.authorized:
        raise ValueError("请明确授权归档所选结论")
    market._day(request.evidence_date)
    check_research_text(request.turn, request.title, request.source, request.excerpt)
    session = store.get("sessions", request.session_id)
    context = session.get("context")
    if context:
        context = {k: context[k] for k in ("kind", "id", "label")}
    if request.previous_id is None:
        series = fingerprint(["series", request.session_id, request.turn, request.title])
        version = 1
    else:
        previous = get_active_report(store, request.previous_id)
        if request.title != previous["title"]:
            raise ValueError("新版本须沿用原报告标题")
        series, version = previous["series_id"], previous["version"] + 1
    key = _key(series, version)
    data = dict(request.model_dump(exclude={"authorized"}), series_id=series,
                version=version, context=context)
    digest = fingerprint(data)

    def retry():
        saved = get_active_report(store, key)
        if saved["digest"] != digest:
            raise Conflict("报告已有新版本，请刷新后重试")
        return saved

    # A retry may arrive after the in-memory chat stream has been evicted.
    if store.find("reports", key) is not None:
        return retry()
    events = [e for e in chat.session(request.session_id).events if e["turn"] == request.turn]
    if (not events or events[-1]["type"] != "done"
            or any(e["type"] in ("cancelled", "error", "done") for e in events[:-1])):
        raise ValueError("仅能归档成功完成的研究轮次")
    # A tool call, approval or decision separates earlier commentary from the
    # final answer. Never splice independent messages across this boundary.
    tail = []
    for event in reversed(events[:-1]):
        if event["type"] != "delta":
            break
        tail.append(event["text"])
    visible = "".join(reversed(tail))
    if request.excerpt not in visible:
        raise ValueError("摘录必须是该轮可见回复的连续原文")

    def save(_):
        # Recheck the previous version under the same write lock as the insertion.
        _check_unused(store, key)
        if request.previous_id:
            get_active_report(store, request.previous_id)
        return dict(data, digest=digest)

    try:
        return _public(store.put("reports", key, save))
    except Conflict:
        if store.find("reports", key) is None:
            raise
        return retry()


def _purge_plan(store, ids):
    """A trash selection refers to exact versions. Never break an immutable version chain."""
    selected = set(ids)
    if len(selected) != len(ids):
        raise ValueError("请勿重复选择文档")
    rows = store.snapshot("reports", "report_status", "sessions", "archives", "theses",
                          "viewpoints", "deadlines", "routine_runs", "deleted_theses")
    versions = {r["id"]: r for r in rows["reports"]}
    status = {r["id"]: r for r in rows["report_status"] if r["deleted"] and not r.get("purged")}
    if not (selected <= versions.keys() and selected <= status.keys()):
        raise Conflict("回收站已变化，请刷新后重新核对")

    # Protect the whole series if a referenced sibling would lose its predecessor.
    reasons = {}

    def retain(key, reason):
        if key in versions:
            reasons.setdefault(versions[key]["series_id"], reason)

    retired = {r["id"] for r in rows["deleted_theses"]}
    for row in rows["theses"]:
        if row.get("series_id") not in retired and row["origin"]["kind"] == "report":
            retain(row["origin"]["id"], "已关联手动论点")
    for kind, reason in (("viewpoints", "已关联论点分析"), ("deadlines", "已关联事件日历")):
        for row in rows[kind]:
            retain(row["report_id"], reason)
    for row in rows["archives"]:
        retain(row["saved"].get("report"), "已关联会话归档材料")
    for row in rows["routine_runs"]:
        for entry in row.get("reports", []):
            retain(entry["report_id"], "已关联定时任务")
    for row in rows["sessions"]:
        context = row.get("context") or {}
        if not row.get("deleted") and context.get("kind") == "report":
            retain(context["id"], "已关联研究会话或其他文档")
    for row in rows["reports"]:
        context = row.get("context") or {}
        if context.get("kind") == "report":
            source = versions.get(context["id"])
            # A revision may be written from a discussion of its own predecessor.
            # Such references disappear with the complete series, never a partial purge.
            if source and source["series_id"] != row["series_id"]:
                retain(source["id"], "已关联研究会话或其他文档")
        if row["id"] not in selected:
            retain(row["id"], "同一文档的所有版本须一起清除")

    blocked, stamps = {}, {}
    for key in ids:
        row = _public(versions[key])
        stamps[key] = (row["digest"], status[key]["rev"])
        if row["series_id"] in reasons:
            blocked[key] = reasons[row["series_id"]]
    return {"blocked": blocked, "approval": fingerprint(["purge-reports", stamps, blocked])}


def list_reports(store):
    rows = store.snapshot("reports", "report_status")
    deleted = {r["id"] for r in rows["report_status"] if r["deleted"] or r.get("purged")}
    ordered = sorted(rows["reports"], key=lambda r: (r["updated"], r["id"]), reverse=True)
    return [dict(_public(row), deleted=row["id"] in deleted) for row in ordered]


def register(app, store, chat):
    @app.get("/api/reports")
    def versions():
        return list_reports(store)

    @app.post("/api/reports/trash/preview")
    def preview(body: TrashSelection):
        return _purge_plan(store, body.ids)

    @app.post("/api/reports/trash/purge")
    def purge(body: Purge):
        if not body.confirmed:
            raise ValueError("请确认彻底删除，操作不可撤销")
        with store.atomic() as tx:
            plan = _purge_plan(tx, body.ids)
            if plan["approval"] != body.approval:
                raise Conflict("文档或关联记录已变化，请重新核对")
            allowed = set(body.ids) - plan["blocked"].keys()
            if not allowed:
                raise Conflict("所选版本均有关联，已保留在回收站")
            for key in allowed:
                tx.erase("reports", key, rev=1)
                tx.put("report_status", key, {"deleted": True, "purged": True},
                       tx.get("report_status", key)["rev"])
            # Retain only a deduplication marker so retries don't issue new model calls.
            for kind in ("stock_analyses", "imports"):
                for row in tx.all(kind):
                    if row.get("report_id") in allowed:
                        tx.put(kind, row["id"], {"purged": True}, row["rev"])
            return {"removed": len(allowed), "blocked": plan["blocked"]}

    @app.post("/api/reports/{key}/status")
    def status(key: Key, body: Status):
        with store.atomic() as tx:
            row = get_report(tx, key)
            old = tx.find("report_status", key) or {}
            if old.get("deleted", False) != body.deleted:
                tx.put("report_status", key, body.model_dump(), old.get("rev", 0))
            return dict(row, deleted=body.deleted)

    @app.post("/api/reports")
    async def archive(body: Archive):
        return _archive(store, chat, body)

    @app.get("/api/reports/{key}/compare/{other}")
    def compare(key: Key, other: Key):
        left, right = get_report(store, key), get_report(store, other)
        if left["series_id"] != right["series_id"]:
            raise ValueError("仅能比较同一报告的版本")
        before, after = left["excerpt"].split("\n"), right["excerpt"].split("\n")
        lines = []
        for op, a, b, c, d in SequenceMatcher(None, before, after).get_opcodes():
            kind = "same" if op == "equal" else "removed"
            lines.extend({"kind": kind, "text": text} for text in before[a:b])
            if op != "equal":
                lines.extend({"kind": "added", "text": text} for text in after[c:d])
        return {"before_id": key, "after_id": other, "lines": lines}
