"""Due-date retrospectives over immutable theses. Market data never enters the store."""
from __future__ import annotations

from typing import Literal

from pydantic import Field, StrictBool

from ..backtest.data import fingerprint
from ..market import parse_symbol
from ..research import attribution
from . import events, retrospective_paper, reviews
from . import store as records
from .reports import check_research_text
from .store import Conflict
from .theses import (
    Day,
    Input,
    Key,
    Note,
    _day,
    _local,
    get_thesis,
    require_active,
    visible_theses,
)


class Compare(Input):
    thesis_id: Key
    symbol: str | None = Field(default=None, min_length=1, max_length=16)
    paper_id: Key | None = None


class Save(Compare):
    draft_id: Key
    preview_id: Key | None = None
    comparison_gap: str = Field(default="", max_length=300)
    judgment: Literal["supported", "refuted", "unclear"]
    outcome: Note
    date: Day
    source: str = Field(min_length=1, max_length=300)
    execution: Literal["as_planned", "deviated", "unfilled", "no_plan"]
    execution_note: Note
    limit: Literal["none", "price_limit", "suspension", "capital", "pending", "no_signal", "other"]
    unfilled_reason: str = Field(default="", max_length=300)
    lesson: Note
    authorized: StrictBool


def _key(thesis_id):
    return fingerprint(["retrospective", thesis_id])


def _thesis(store, key, at):
    thesis = get_thesis(store, key)
    if thesis["id"] != key or _local(thesis["updated"]) > at:
        raise Conflict("原论点版本不一致或尚不可见")
    if _day(thesis["review_on"]) > at.date():
        raise Conflict("未到这版论点的复核日")
    return thesis


def _basis(thesis, latest):
    origin = thesis["origin"]
    code = parse_symbol(origin["label"]).canonical if origin["kind"] == "watch" else None
    fields = ("id", "title", "version", "updated", "hypothesis", "invalid_if", "review_on")
    return dict({k: thesis[k] for k in fields}, symbol=code, latest=latest)


def _latest(store, thesis, at):
    return not any(t["series_id"] == thesis["series_id"] and t["version"] > thesis["version"]
                   for t in visible_theses(store, at, at.date()))


def _in_window(thesis, stamp, at):
    saved = _local(stamp)
    return (_local(thesis["updated"]) <= saved <= at
            and saved.date() <= _day(thesis["review_on"]))


def _decisions(store, thesis, at, keys=None):
    # A saved retrospective resolves exactly its own set, even on the same day.
    rows = (store.snapshot("reviews")["reviews"] if keys is None
            else [store.get("reviews", key) for key in keys])
    items = []
    for row in rows:
        if (row["thesis_id"] == thesis["id"] and row["status"] == "confirmed"
                and _in_window(thesis, row["updated"], at)):
            reviews._checked(row, row["id"])
            if row["confirmation"]["updated"] != row["updated"]:
                raise ValueError("评审决定的确认时间不一致")
            items.append(dict(row["confirmation"], id=row["id"]))
    items.sort(key=lambda r: (r["updated"], r["id"]), reverse=True)
    return items, fingerprint([thesis["digest"], items])


def _draft(store, thesis, at):
    basis = _basis(thesis, _latest(store, thesis, at))
    decisions, digest = _decisions(store, thesis, at)
    facts = []
    rows = store.snapshot("events", "deleted_events")
    deleted = {r["id"] for r in rows["deleted_events"]}
    for row in rows["events"]:
        if (row["id"] in deleted or row["thesis_id"] != thesis["id"] or row["kind"] == "catalyst"
                or not _in_window(thesis, row["updated"], at)):
            continue
        event = events._checked("events", row)
        if _local(thesis["updated"]).date() <= _day(event["date"]) <= _local(event["updated"]).date():
            facts.append({k: event[k] for k in ("id", "kind", "date", "text", "source")})
    facts.sort(key=lambda r: (r["date"], r["id"]), reverse=True)
    papers = (retrospective_paper.options(store, basis["symbol"], _local(thesis["updated"]), at)
              if basis["symbol"] else [])
    return {"today": at.date().isoformat(), "basis": basis, "events": facts, "reviews": decisions,
            "draft_id": digest, "papers": papers}


def _symbol(thesis, body):
    original = _basis(thesis, False)["symbol"]
    code = parse_symbol(body.symbol).canonical if body.symbol else None
    if original and original != code:
        raise ValueError("比较标的必须与原追踪股票一致")
    if body.paper_id and not original:
        raise ValueError("原论点未绑定股票，不能关联模拟账户")
    return code


def _preview(store, thesis, body, at):
    code = _symbol(thesis, body)
    if not code:
        raise ValueError("请指定用于比较的证券代码")
    start = _local(thesis["updated"])
    performance, dates = attribution.compare(code, start, _day(thesis["review_on"]), at)
    if performance["synthetic"]:
        raise ValueError("复盘仅支持真实行情")
    paper = retrospective_paper.summarize(store, body.paper_id, code, start, at, dates) if body.paper_id else None
    digest = fingerprint([thesis["digest"], performance, paper])
    return {"preview_id": digest, "performance": performance, "paper": paper}, dates


def _validate(thesis, body):
    if not _local(thesis["updated"]).date() <= _day(body.date) <= _day(thesis["review_on"]):
        raise ValueError("结果可得日须在原论点保存日至复核日之间")
    if bool(body.preview_id) == bool(body.comparison_gap):
        raise ValueError("请核对同期比较，或单独注明未对照原因")
    if not body.preview_id and (body.paper_id or body.symbol != _basis(thesis, False)["symbol"]):
        raise ValueError("未对照时不能添加比较标的或模拟账户")
    if body.execution == "no_plan" and body.limit != "none":
        raise ValueError("无执行计划时不能填写成交限制")
    if body.execution == "unfilled" and body.limit == "none":
        raise ValueError("未成交时请选择限制或原因")
    if bool(body.unfilled_reason) != (body.limit != "none"):
        raise ValueError("存在成交限制时须单独填写未成交原因，无限制时请留空")
    notes = [body.outcome, body.source, body.execution_note, body.lesson,
             body.comparison_gap, body.unfilled_reason]
    check_research_text(*(s for s in notes if s), "\n".join(notes))


def _checked(row, key, at):
    fields = {k: v for k, v in row.items() if k not in ("id", "digest", "rev")}
    if (row.get("id") != key or row.get("rev") != 1 or row.get("digest") != fingerprint(fields)
            or key != _key(fields["thesis_id"])):
        raise ValueError("复盘记录编号或内容指纹不一致")
    if _local(row["updated"]) > at:
        raise Conflict("该复盘记录尚不可见")
    return row


def completed_by_thesis(rows, at, cutoff):
    """Map each immutable thesis version to its retrospective as visible at the cutoff."""
    return {_checked(row, row["id"], at)["thesis_id"]: row["id"] for row in rows
            if (saved := _local(row["updated"])) <= at and saved.date() <= cutoff}


def _detail(store, row, key):
    _checked(row, key, _local(records.now()))
    saved = _local(row["updated"])
    thesis = _thesis(store, row["thesis_id"], saved)
    decisions, digest = _decisions(store, thesis, saved, row["review_ids"])
    if digest != row["draft_id"]:
        raise ValueError("原论点或评审决定与复盘时不一致")
    private = {"rev", "request_sha256", "review_ids", "draft_id", "latest"}
    return dict({k: v for k, v in row.items() if k not in private},
                basis=_basis(thesis, row["latest"]), reviews=decisions)


def _save(store, body):
    if not body.authorized:
        raise ValueError("请先核对原判断、结果与执行情况")
    key = _key(body.thesis_id)
    request = fingerprint(body.model_dump(exclude={"authorized"}))

    def retry(row):
        item = _detail(store, row, key)
        if request != row["request_sha256"]:
            raise Conflict("该版本已有复盘，不能覆盖，请打开原记录")
        return item

    existing = store.find("retrospectives", key)
    if existing:
        return retry(existing)
    at = _local(records.now())
    require_active(store, body.thesis_id)
    thesis = _thesis(store, body.thesis_id, at)
    _validate(thesis, body)
    if _decisions(store, thesis, at)[1] != body.draft_id:
        raise Conflict("论点或评审决定已变化，请重新核对")
    preview = {"performance": None, "paper": None}
    if body.preview_id:
        # No network request under the SQLite write lock.
        preview, dates = _preview(store, thesis, body, at)
        if preview["preview_id"] != body.preview_id:
            raise Conflict("行情、基准或模拟摘要与预览不一致，请重新对照")

    def confirmed(stamp):
        saved = _local(stamp)
        if saved < at:
            raise Conflict("复盘期间系统时间回退，请重新核对")
        require_active(store, body.thesis_id)
        current = _thesis(store, body.thesis_id, saved)
        decisions, digest = _decisions(store, current, saved)
        if digest != body.draft_id:
            raise Conflict("论点或评审决定已变化，请重新核对")
        if body.paper_id:
            paper = retrospective_paper.summarize(store, body.paper_id, preview["performance"]["symbol"],
                                                  _local(current["updated"]), saved, dates)
            if paper != preview["paper"]:
                raise Conflict("模拟摘要已变化，请重新对照")
        data = body.model_dump(exclude={"authorized", "symbol", "preview_id", "paper_id"})
        data.update(updated=stamp, request_sha256=request, review_ids=[d["id"] for d in decisions],
                    title=current["title"], version=current["version"], review_on=current["review_on"],
                    latest=_latest(store, current, saved), symbol=_symbol(current, body),
                    performance=preview["performance"], paper=preview["paper"])
        return dict(data, digest=fingerprint(data))

    try:
        row = store.put("retrospectives", key, confirmed)
    except Conflict:
        existing = store.find("retrospectives", key)
        if existing:
            return retry(existing)
        raise
    return _detail(store, row, key)


def retrospective_context(store, key):
    item = _detail(store, store.get("retrospectives", key), key)
    label = f'{item["title"]} · v{item["version"]} · 判断复盘'
    data = {k: item[k] for k in ("basis", "reviews", "updated", "judgment", "outcome", "date", "source",
                                  "execution", "execution_note", "limit", "unfilled_reason", "lesson",
                                  "comparison_gap", "performance", "paper")}
    for field in ("performance", "paper"):
        if data[field]:
            data[field].pop("input_sha256")
    return label, data


def register(app, store):
    @app.get("/api/retrospectives")
    def index():
        at = _local(records.now())
        today = at.date()
        rows = store.snapshot("retrospectives")["retrospectives"]
        theses = visible_theses(store, at, today)
        latest = {t["series_id"]: t["id"] for t in reversed(theses)}
        items = []
        for row in rows:
            if _local(row["updated"]) <= at:
                _checked(row, row["id"], at)
                items.append({k: row[k] for k in ("id", "thesis_id", "title", "version", "updated",
                                                 "review_on", "judgment", "execution", "limit", "symbol")})
        return {"today": today.isoformat(), "theses": [_basis(t, latest[t["series_id"]] == t["id"]) for t in theses],
                "items": sorted(items, key=lambda r: r["updated"], reverse=True)}

    @app.get("/api/retrospectives/draft/{key}")
    def draft(key: Key):
        at = _local(records.now())
        require_active(store, key)
        return _draft(store, _thesis(store, key, at), at)

    @app.post("/api/retrospectives/preview")
    def preview(body: Compare):
        at = _local(records.now())
        require_active(store, body.thesis_id)
        return _preview(store, _thesis(store, body.thesis_id, at), body, at)[0]

    @app.get("/api/retrospectives/{key}")
    def detail(key: Key):
        return _detail(store, store.get("retrospectives", key), key)

    @app.post("/api/retrospectives")
    def save(body: Save):
        return _save(store, body)
