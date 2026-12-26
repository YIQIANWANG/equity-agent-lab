"""One deadline per source, projected into stock, research and home calendars."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from ..backtest.data import fingerprint
from . import events, retrospectives, theses
from . import store as records
from .reports import check_research_text
from .store import Conflict
from .theses import Day, Input, _day, _local

Ref = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")]


class Deadline(Input):
    kind: Literal["stock", "viewpoint"]
    source_id: Ref
    report_id: Ref
    due_on: Day
    title: str = Field(min_length=1, max_length=200)
    symbol: str | None = Field(default=None, pattern=r"^[0-9]{6}\.(SH|SZ)$")
    detail: str = Field(default="", max_length=1000)
    done: bool = False


def deadline_id(kind, source_id):
    return fingerprint(["deadlines", kind, source_id])


def put_deadline(store, kind, source_id, *, title, due_on, report_id, symbol=None, detail="", done=False, rev=0):
    """Call inside the source writer's atomic transaction. Never move an existing reference."""
    body = Deadline(kind=kind, source_id=source_id, report_id=report_id, title=title, due_on=due_on,
                    symbol=symbol, detail=detail, done=done)
    _day(body.due_on)
    check_research_text(body.title, body.detail or body.title)
    if kind == "stock" and not symbol:
        raise ValueError("个股观察缺少标的")
    key = deadline_id(body.kind, body.source_id)
    if rev:
        old = store.get("deadlines", key)
        if old["done"] or (old["report_id"], old["symbol"]) != (body.report_id, body.symbol):
            raise Conflict("已结案或来源变化")
    data = body.model_dump()
    return store.put("deadlines", key, dict(data, digest=fingerprint(data)), rev)


def calendar(store, scope):
    at = _local(records.now())
    today = at.date().isoformat()
    raw = store.snapshot("theses", "events", "retrospectives", "deadlines",
                         "deleted_theses", "deleted_events", "deleted_reminders")
    retired = {r["id"] for r in raw["deleted_theses"]}
    dismissed = {r["id"] for r in raw["deleted_reminders"]}
    removed = {r["id"] for r in raw["deleted_events"]}
    rows = []

    def add(row, source, kind, title, detail, due, done, href, stock, research=True):
        if (scope == "stock" and not stock) or (scope == "research" and not research):
            return
        status = "done" if done else "late" if due < today else "today" if due == today else "future"
        rows.append({"id": row["id"], "updated": row["updated"], "source": source, "kind": kind,
                     "title": title, "detail": detail, "date": due, "status": status, "href": href})

    latest = {}
    for row in raw["theses"]:
        if row["series_id"] not in retired and _local(row["updated"]) <= at:
            item = theses._public(row)
            previous = latest.get(item["series_id"])
            if previous is None or item["version"] > previous["version"]:
                latest[item["series_id"]] = item
    finished = retrospectives.completed_by_thesis(raw["retrospectives"], at, at.date())
    current = {t["id"]: t for t in latest.values()}
    for key, t in current.items():
        if key in dismissed:
            continue
        target = "retrospectives/" + finished[key] if key in finished else "events/" + key
        add(t, "review", "论点复核", t["title"], t["hypothesis"], t["review_on"], key in finished,
            target, t["origin"]["kind"] == "watch")
    items = [events._checked("events", r) for r in raw["events"]
             if r["id"] not in removed and r["thesis_id"] in current and _local(r["updated"]) <= at]
    checked = {r["catalyst_id"] for r in items if r["catalyst_id"]}
    for event in items:
        t = current[event["thesis_id"]]
        plan = event["kind"] == "catalyst"
        add(event, "event", "披露计划" if plan else "研究证据", event["text"], t["title"], event["date"],
            not plan or event["id"] in checked, "events/item/" + event["id"], t["origin"]["kind"] == "watch")
    for row in raw["deadlines"]:
        if _local(row["updated"]) > at:
            continue
        data = Deadline.model_validate({k: row[k] for k in Deadline.model_fields})
        if row["id"] != deadline_id(data.kind, data.source_id) or row["digest"] != fingerprint(data.model_dump()):
            raise ValueError("日历记录与来源不一致")
        research = data.kind == "viewpoint"
        add(row, "deadline", "观点复核" if research else "个股观察", data.title, data.detail, data.due_on,
            data.done, "reports/" + data.report_id, bool(data.symbol), research)
    rows.sort(key=lambda r: (r["status"] == "done", r["date"], r["id"]))
    return {"today": today, "items": rows}


def register(app, store):
    @app.get("/api/calendar")
    def read(scope: Literal["all", "research", "stock"] = "all"):
        return calendar(store, scope)
