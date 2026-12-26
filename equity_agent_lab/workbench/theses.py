"""User-confirmed, append-only research judgments with Shanghai end-of-day replay."""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from ..backtest.data import fingerprint
from ..market import SHANGHAI
from . import store as records
from .reports import check_research_text, get_active_report
from .store import Conflict
from .watch import get_watch

Key = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Kind = Literal["watch", "report"]
Day = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
Note = Annotated[str, Field(min_length=1, max_length=500)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Origin(Input):
    kind: Kind
    id: Key
    version: int = Field(gt=0)


class Evidence(Input):
    text: Note
    date: Day
    source: str = Field(min_length=1, max_length=300)


class Thesis(Input):
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    previous_id: Key | None = None
    origin: Origin
    title: str = Field(min_length=1, max_length=100)
    hypothesis: str = Field(min_length=1, max_length=1000)
    invalid_if: Note
    review_on: Day
    support: list[Evidence] = Field(max_length=12)
    opposition: list[Evidence] = Field(max_length=12)
    context: list[Evidence] = Field(default_factory=list, max_length=12)
    support_note: str = Field(default="", max_length=300)
    opposition_note: str = Field(default="", max_length=300)
    support_gap: str = Field(default="", max_length=300)
    opposition_gap: str = Field(default="", max_length=300)
    authorized: StrictBool


def _day(text):
    try:
        parsed = date.fromisoformat(text)
        if parsed.isoformat() != text:
            raise ValueError
        return parsed
    except ValueError:
        raise ValueError("请按 YYYY-MM-DD 输入有效日期") from None


def _local(stamp):
    return datetime.fromisoformat(stamp).astimezone(SHANGHAI)


def _validate(body, today):
    if _day(body.review_on) < today:
        raise ValueError("复核日期不能早于上海今天")
    check_research_text(body.title, body.hypothesis, body.invalid_if)
    for note in (body.support_note, body.opposition_note):
        if note:
            check_research_text(note)
    seen = set()
    for side, gap in ((body.support, body.support_gap), (body.opposition, body.opposition_gap), (body.context, None)):
        if gap is not None and bool(side) == bool(gap):
            raise ValueError("支持与反对两侧均需列出证据，无证据的一侧请单独说明缺口")
        if gap:
            check_research_text(gap)
        for item in side:
            check_research_text(item.text, item.source)
            if _day(item.date) > today:
                raise ValueError("证据可得日不能晚于上海今天")
            entry = (item.text, item.date, item.source)
            if entry in seen:
                raise ValueError("同一条证据请勿重复列入")
            seen.add(entry)


def _source(store, ref, at):
    if ref.kind == "watch":
        row = get_watch(store, ref.id)
        label, version = row["symbol"], row["rev"]
    else:
        row = get_active_report(store, ref.id)
        label, version = row["title"], row["version"]
        if _day(row["evidence_date"]) > at.date():
            raise ValueError("报告引用的证据尚不可用")
    if version != ref.version or _local(row["updated"]) > at:
        raise Conflict("来源版本已变化或尚不可见，请重新打开来源")
    return row, dict(ref.model_dump(), label=label)


def _prefill(text, limit):
    # Legacy watch entries can contain unchecked text. Never copy a partial claim.
    if len(text) > limit:
        return ""
    try:
        check_research_text(text)
    except ValueError:
        return ""
    return text


def _draft(store, ref):
    at = _local(records.now())
    row, origin = _source(store, ref, at)
    if ref.kind == "watch":
        title, hypothesis, invalid = row["symbol"] + " 研究论点", row["reason"], row["invalid_if"]
        candidates = [(e["note"], e["source"], e["date"]) for e in row["events"]]
    else:
        title, invalid = row["title"], ""
        hypothesis = re.split(r"(?<=[。！？])|\n", row["excerpt"].strip(), maxsplit=1)[0]
        candidates = [(row["excerpt"], row["source"], row["evidence_date"])]
    # An event date is only a suggestion. Users must verify availability and direction.
    suggestions = []
    for text, source, day in candidates:
        if _day(day) <= at.date() and len(text) <= 500 and len(source) <= 300:
            try:
                check_research_text(text, source)
            except ValueError:
                continue
            suggestions.append({"text": text, "source": source, "date": day})
    return {"origin": origin, "today": at.date().isoformat(), "title": title[:100],
            "hypothesis": _prefill(hypothesis, 1000), "invalid_if": _prefill(invalid, 500),
            "suggestions": suggestions}


def _key(series, version):
    return fingerprint(["thesis", series, version])


def _public(row):
    data = {k: v for k, v in row.items() if k not in ("id", "rev", "digest")}
    if (row["rev"] != 1 or row["digest"] != fingerprint(data)
            or row["id"] != _key(data["series_id"], data["version"])):
        raise ValueError("论点版本或指纹不一致")
    return dict(data, id=row["id"], digest=row["digest"])


def get_thesis(store, key):
    return _public(store.get("theses", key))


def require_active(store, key):
    row = get_thesis(store, key)
    if store.find("deleted_theses", row["series_id"]):
        raise Conflict("论点已删除，请刷新列表")
    return row


def _save(store, body):
    if not body.authorized:
        raise ValueError("请先人工核对论点、证据和复核计划")
    previous = require_active(store, body.previous_id) if body.previous_id else None
    if previous:
        series, version = previous["series_id"], previous["version"] + 1
    else:
        series, version = fingerprint(["thesis-series", body.request_id]), 1
    if store.find("deleted_theses", series):
        raise Conflict("论点已删除，无法重放原请求")
    key = _key(series, version)
    data = body.model_dump(exclude={"request_id", "authorized"})
    # Preserve pre-M36 digests on retries, without changing old stored versions.
    for name in ("context", "support_note", "opposition_note"):
        if not data[name]:
            del data[name]
    data.update(series_id=series, version=version)

    def retry(row):
        saved = _public(row)
        candidate = dict(data, updated=saved["updated"],
                         origin=dict(data["origin"], label=saved["origin"]["label"]))
        if fingerprint(candidate) != saved["digest"]:
            raise Conflict("此版本已保存其他内容，请刷新后核对")
        return saved

    # A lost response can be retried even after the review date or source has changed.
    existing = store.find("theses", key)
    if existing:
        return retry(existing)
    at = _local(records.now())
    _validate(body, at.date())
    if previous:
        if dict(data["origin"], label=previous["origin"]["label"]) != previous["origin"]:
            raise Conflict("修订不能替换原始来源")
        if _local(previous["updated"]) > at:
            raise Conflict("请核对服务器时间后再修订")

    def confirmed(stamp):
        # Take the official timestamp and recheck the source after acquiring the lock.
        saved = _local(stamp)
        if saved < at or saved.date() != at.date():
            raise Conflict("保存时已跨日或系统时间变化，请重新核对日期")
        if store.find("deleted_theses", series):
            raise Conflict("论点已删除，无法保存修订")
        origin = previous["origin"] if previous else _source(store, body.origin, saved)[1]
        values = dict(data, origin=origin, updated=stamp)
        return dict(values, digest=fingerprint(values))

    try:
        return _public(store.put("theses", key, confirmed))
    except Conflict:
        existing = store.find("theses", key)
        if existing:
            return retry(existing)
        raise


def visible_theses(store, at, cutoff, *, historical=False):
    # Never reconstruct an earlier judgment from today's watch or a later report.
    items = []
    removed = {r["id"] for r in store.all("deleted_theses")
               if not historical or _local(r["updated"]).date() <= cutoff}
    for row in store.all("theses"):
        if row["series_id"] in removed:
            continue
        saved = _local(row["updated"])
        if saved <= at and saved.date() <= cutoff:
            items.append(_public(row))
    items.sort(key=lambda r: (r["updated"], r["version"]), reverse=True)
    return items


def register(app, store):
    @app.get("/api/theses/draft/{kind}/{key}")
    def draft(kind: Kind, key: Key, version: int = Query(gt=0)):
        return _draft(store, Origin(kind=kind, id=key, version=version))

    @app.post("/api/theses")
    def save(body: Thesis):
        return _save(store, body)

    @app.get("/api/theses")
    def versions(as_of: str | None = None):
        at = _local(records.now())
        cutoff = _day(as_of) if as_of is not None else at.date()
        if cutoff > at.date():
            raise ValueError("回看日期不能晚于上海今天")
        return {"today": at.date().isoformat(), "as_of": cutoff.isoformat(),
                "items": visible_theses(store, at, cutoff, historical=as_of is not None)}
