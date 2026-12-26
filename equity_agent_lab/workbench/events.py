"""Confirmed catalysts, evidence and immutable, per-thesis change briefs."""
from __future__ import annotations

import unicodedata
from typing import Literal

from pydantic import StrictBool

from ..backtest.data import fingerprint
from . import store as records
from .reports import check_research_text
from .store import Conflict
from .theses import (
    Evidence,
    Input,
    Key,
    _day,
    _local,
    get_thesis,
    require_active,
    visible_theses,
)


class Event(Evidence):
    thesis_id: Key
    kind: Literal["catalyst", "support", "opposition", "neutral"]
    catalyst_id: Key | None = None
    authorized: StrictBool


class Brief(Input):
    thesis_id: Key
    event_ids: list[Key]
    prior_plan_ids: list[Key] | None = None
    authorized: StrictBool


def _subject(text):
    return " ".join(unicodedata.normalize("NFKC", text).split())


def _key(kind, data):
    if kind == "briefs":
        return fingerprint([kind, data["thesis_id"], sorted(data["event_ids"])])
    # Reposting the same fact with a different attribution is not a second signal.
    return fingerprint([kind, data["thesis_id"], data["kind"] == "catalyst",
                        data["date"], _subject(data["text"])])


def _checked(kind, row, key=None):
    data = {k: v for k, v in row.items() if k not in ("id", "rev", "digest")}
    if (row["rev"] != 1 or row["digest"] != fingerprint(data)
            or row["id"] != _key(kind, data) or (key is not None and row["id"] != key)):
        raise ValueError("事件或简报的内容与指纹不一致")
    return dict(data, id=row["id"])


def _summary(thesis):
    return {k: thesis[k] for k in ("id", "series_id", "version", "title", "hypothesis",
                                   "invalid_if", "review_on", "updated")}


def _calendar(store, as_of):
    from .retrospectives import completed_by_thesis

    at = _local(records.now())
    cutoff = _day(as_of) if as_of is not None else at.date()
    if cutoff > at.date():
        raise ValueError("回看日期不能晚于上海今天")

    def visible(kind):
        return [_checked(kind, row) for row in store.all(kind)
                if (saved := _local(row["updated"])) <= at and saved.date() <= cutoff]

    # Read references before their immutable targets, including at equal timestamps.
    completed = completed_by_thesis(store.all("retrospectives"), at, cutoff)
    reports = visible("briefs")
    def removed(kind):
        return {r["id"] for r in store.all(kind)
                if as_of is None or _local(r["updated"]).date() <= cutoff}

    dismissed = removed("deleted_reminders")
    deleted = removed("deleted_events")
    items = visible("events")
    theses = [dict(_summary(t), retrospective_id=completed.get(t["id"]))
              for t in visible_theses(store, at, cutoff, historical=as_of is not None)]
    ids = {r["id"] for r in theses}
    for t in theses:
        if t["id"] in dismissed:
            t["reminder_deleted"] = True
    items = [e for e in items if e["thesis_id"] in ids and e["id"] not in deleted]
    reports = [r for r in reports if r["thesis_id"] in ids]
    return {"today": at.date().isoformat(), "as_of": cutoff.isoformat(),
            "theses": theses, "items": items, "reports": reports}


def _check_event(body, thesis, items, today):
    day = _day(body.date)
    if body.kind == "catalyst":
        if body.catalyst_id or day < today:
            raise ValueError("计划不能关联其他计划，计划日不能早于上海今天")
        return
    if day > today:
        raise ValueError("证据可得日不能晚于上海今天")
    if body.kind == "neutral" and not body.catalyst_id:
        raise ValueError("无方向的核对结果必须关联计划")
    if any(e["date"] == body.date and _subject(e["text"]) == _subject(body.text)
           for e in thesis["support"] + thesis["opposition"] + thesis.get("context", [])):
        raise Conflict("此版论点已包含这条证据，请勿重复录入")
    if body.catalyst_id:
        if not any(e["id"] == body.catalyst_id and e["kind"] == "catalyst" for e in items):
            raise ValueError("请关联同一论点版本的计划")
        if any(e["catalyst_id"] == body.catalyst_id for e in items):
            raise Conflict("计划已有核对结果，请刷新后核实")


def _timeline(store, thesis_id, at):
    thesis = require_active(store, thesis_id)
    reports = [_checked("briefs", r) for r in store.all("briefs") if r["thesis_id"] == thesis_id]
    deleted = {r["id"] for r in store.all("deleted_events")}
    items = [_checked("events", r) for r in store.all("events")
             if r["thesis_id"] == thesis_id and r["id"] not in deleted]
    if thesis["id"] != thesis_id or any(_local(row["updated"]) > at for row in [thesis, *items, *reports]):
        raise Conflict("所选论点的记录尚不可见，请核对系统时间")
    return thesis, items, reports


def _check_batch(body, items, reports):
    covered = {key for row in reports for key in row["event_ids"]}
    pending = {row["id"] for row in items} - covered
    if set(body.event_ids) != pending:
        raise Conflict("本期新增事件已变化，请刷新后重新预览")


def _save(store, body):
    if not body.authorized:
        raise ValueError("请先核对并确认保存")
    at = _local(records.now())
    event = isinstance(body, Event)
    if event:
        check_research_text(body.text, body.source)
    else:
        if len(set(body.event_ids)) != len(body.event_ids):
            raise ValueError("简报内不能重复选择同一事件")
        if not body.event_ids:
            _, items, reports = _timeline(store, body.thesis_id, at)
            _check_batch(body, items, reports)
            return False, None

    kind = "events" if event else "briefs"
    data = body.model_dump(exclude={"authorized", "prior_plan_ids"})
    key = _key(kind, data)

    def confirmed(stamp):
        # Store.put holds BEGIN IMMEDIATE across the check and insert. Concurrent
        # outcomes and reports therefore cannot claim the same plan or evidence.
        now = _local(stamp)
        if now < at or now.date() != at.date():
            raise Conflict("保存时已跨日或系统时间变化，请重新核对")
        thesis, items, reports = _timeline(store, body.thesis_id, now)
        if any(r["id"] == key for r in (items if event else reports)):
            raise Conflict("此记录已保存")
        if event:
            _check_event(body, thesis, items, now.date())
        else:
            _check_batch(body, items, reports)
            pending = set(body.event_ids)
            references = {e["catalyst_id"] for e in items if e["id"] in pending}
            # Pin only plans still visible at publication. Calendar deletions cannot
            # change a published brief, even when the referenced plan is older.
            prior = sorted(e["id"] for e in items if e["id"] in references and e["id"] not in pending)
            if body.prior_plan_ids is not None and sorted(body.prior_plan_ids) != prior:
                raise Conflict("对应计划已变化，请刷新后重新预览")
            data.update(version=len(reports) + 1, event_ids=sorted(pending), prior_plan_ids=prior)
        values = dict(data, updated=stamp)
        return dict(values, digest=fingerprint(values))

    try:
        return True, _checked(kind, store.put(kind, key, confirmed))
    except Conflict:
        # The first response can be lost. Never return a later outcome or
        # silently change the interpretation of an already recorded fact.
        require_active(store, body.thesis_id)
        if event and store.find("deleted_events", key):
            raise Conflict("本条事件已删除，请勿重复提交") from None
        existing = store.find(kind, key)
        if not existing or _local(existing["updated"]) > _local(records.now()):
            raise
        saved = _checked(kind, existing, key)
        if event and (saved["kind"], saved["catalyst_id"]) != (body.kind, body.catalyst_id):
            raise Conflict("同一事实的方向或关联计划不同，请核对原记录") from None
        return False, saved


def brief_context(store, key):
    report = _checked("briefs", store.get("briefs", key), key)
    at = _local(report["updated"])
    thesis = get_thesis(store, report["thesis_id"])
    if thesis["id"] != report["thesis_id"] or at > _local(records.now()) or _local(thesis["updated"]) > at:
        raise ValueError("简报或论点尚不可见")

    def entry(ref):
        item = _checked("events", store.get("events", ref), ref)
        if item["thesis_id"] != thesis["id"] or _local(item["updated"]) > at:
            raise ValueError("简报引用的事件不可用")
        return item

    items = [entry(ref) for ref in report["event_ids"]]
    prior = {e["catalyst_id"] for e in items if e["catalyst_id"]} - set(report["event_ids"])
    if "prior_plan_ids" in report:
        pinned = set(report["prior_plan_ids"])
        if not pinned <= prior:
            raise ValueError("简报引用的计划与事件不一致")
        prior = pinned
    label = f'{thesis["title"]} · 论点 v{thesis["version"]} · 事件简报第 {report["version"]} 期'
    return label, {"thesis": _summary(thesis), "version": report["version"], "updated": report["updated"],
                   "events": items, "prior_plans": [entry(ref) for ref in sorted(prior)]}


def register(app, store):
    @app.get("/api/events")
    def calendar(as_of: str | None = None):
        return _calendar(store, as_of)

    @app.get("/api/events/reports/{key}")
    def edition(key: Key):
        # A published brief retains its original facts even after calendar deletion.
        data = brief_context(store, key)[1]
        removed = store.find("deleted_theses", data["thesis"]["series_id"]) is not None
        return dict(data, thesis_removed=removed)

    @app.post("/api/events")
    def save(body: Event):
        created, item = _save(store, body)
        return {"created": created, "item": item}

    @app.post("/api/events/reports")
    def publish(body: Brief):
        created, report = _save(store, body)
        return {"created": created, "report": report}
