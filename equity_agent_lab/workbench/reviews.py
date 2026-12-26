"""Five isolated, metered DSH turns over a fixed thesis, followed by a human decision."""
import asyncio
import sqlite3
import time
from typing import Literal

from pydantic import Field, StrictBool

from ..backtest.data import fingerprint
from . import models
from . import review_evidence as evidence
from . import store as records
from .reports import check_research_text
from .store import Conflict
from .theses import Input, Key, Note, _local, get_thesis, require_active


class Start(Input):
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,80}$")
    thesis_id: Key
    model_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    authorized: StrictBool


class Confirm(Input):
    digest: Key
    decision: Literal["retain", "revise", "defer"]
    note: Note
    authorized: StrictBool


def _checked(row, key):
    data = {k: v for k, v in row.items() if k != "digest"}
    if row.get("id") != key or row.get("digest") != fingerprint(data):
        raise ValueError("评审记录或指纹不一致")
    if _local(row["updated"]) > _local(records.now()):
        raise Conflict("评审记录尚不可见，请核对系统时间")
    return row


def _material(store, key, at):
    thesis = get_thesis(store, key)
    if thesis["id"] != key or _local(thesis["updated"]) > _local(at):
        raise Conflict("论点版本不一致或尚不可见")
    return evidence.material(thesis)


def _public(store, row, *, summary=False):
    data = {k: v for k, v in row.items() if k not in ("rev", "material_digest", "confirmed_digest")}
    if summary:
        del data["result"]
    else:
        packet = _material(store, row["thesis_id"], row["started_at"])
        if fingerprint(packet) != row["material_digest"]:
            raise ValueError("论点与发起评审时的材料不一致")
        data["material"] = packet
    return data


def _save(store, key, prior=None, **changes):
    rev = prior["rev"] if prior else 0

    def body(stamp):
        if prior and _local(stamp) < _local(prior["updated"]):
            raise Conflict("评审期间系统时间回退，请核对时间")
        data = dict(prior or {}, **changes, id=key, rev=rev + 1, updated=stamp)
        data.pop("digest", None)
        if not prior:
            require_active(store, data["thesis_id"])
            packet = _material(store, data["thesis_id"], stamp)
            data.update(started_at=stamp, title=packet["title"], version=packet["version"],
                        material_digest=fingerprint(packet))
        if changes.get("confirmation"):
            data["confirmation"] = dict(changes["confirmation"], updated=stamp)
        return dict(data, digest=fingerprint(data))

    return store.put("reviews", key, body, rev)


def review_context(store, key):
    row = _checked(store.get("reviews", key), key)
    if row["status"] != "confirmed":
        raise Conflict("请先核对评审结果并确认决定")
    item = _public(store, row)
    return f'{item["title"]} · v{item["version"]} · 投研评审', {
        k: item[k] for k in ("material", "result", "confirmation", "started_at")}


async def _call(chat, route, key, role, packet, opinions=None, checks=None):
    prompt = evidence.prompt(role, packet, opinions, checks)
    run = chat.run or route.runner(review=True)
    parts, usage = [], {}
    started, status, size = time.monotonic(), "error", 0

    async def deny(_):
        return False

    def emit(kind, data):
        nonlocal size
        if kind == "delta":
            size += len(data)
            if size > 16000:
                raise ValueError("评审回答过长")
            parts.append(data)
        elif kind == "usage":
            usage.update(data)
        elif kind != "session":
            raise ValueError("评审不接受工具或外部资料")

    try:
        await asyncio.wait_for(run(prompt, None, emit, deny), timeout=180)
        text = "".join(parts)
        result = (evidence.parse_risk(text, packet) if role == "risk"
                  else evidence.parse_opinion(role, text, packet))
        status = "done"
        return result
    except asyncio.CancelledError:
        status = "cancelled"
        raise
    finally:
        models.record(chat.catalog, route, "review", started, status, usage, "review/" + key + "/" + role)


class Reviews:
    """The single workbench loop owns launch, cancellation and compare-and-swap transitions."""

    def __init__(self, chat):
        self.chat = chat
        self.store = chat.store
        self.active = {}

    def uses_model(self, model_id):
        return any(model == model_id for model, _ in self.active.values())

    def _state(self, row, key):
        _checked(row, key)
        # The process lock guarantees that another worker cannot own this turn.
        # An abrupt exit or clock rollback can preclude a final database write.
        if row["status"] == "running" and key not in self.active:
            return dict(row, status="failed", error="服务中断，请核对用量后重新发起")
        return row

    async def close(self):
        tasks = [task for _, task in self.active.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def get(self, key):
        return self._state(self.store.get("reviews", key), key)

    def start(self, body):
        if not body.authorized:
            raise ValueError("请核对评审材料并授权模型调用")
        key = fingerprint(["review", body.request_id])
        prior = self.store.find("reviews", key)
        if prior:
            prior = self._state(prior, key)
            if (prior["thesis_id"], prior["model_id"]) != (body.thesis_id, body.model_id):
                raise Conflict("评审请求编号已用于不同的论点或模型")
            return _public(self.store, prior)
        route = self.chat.catalog.resolve(body.model_id)
        for item in self.store.all("reviews"):
            if (item["thesis_id"] == body.thesis_id
                    and self._state(item, item["id"])["status"] in ("running", "ready")):
                raise Conflict("该论点版本已有正在进行或待确认的评审，请从列表打开")
        row = _save(self.store, key, thesis_id=body.thesis_id, model_id=route.id, provider=route.provider,
                    model=route.model, status="running", progress=0, error=None, result=None, confirmation=None)
        item = _public(self.store, row)
        task = asyncio.create_task(self._work(row, route, item["material"]))
        self.active[key] = route.id, task
        task.add_done_callback(lambda done: self._finished(key, done))
        return item

    def _finished(self, key, task):
        self.active.pop(key, None)
        if not task.cancelled() and task.exception() is None:
            return
        # Never persist provider errors, drafts, invalid JSON or transport details.
        try:
            row = _checked(self.store.get("reviews", key), key)
            if row["status"] == "running":
                _save(self.store, key, row, status="failed",
                      error="评审未完成，请核对模型、材料和用量。未发布部分意见。")
        except (ValueError, sqlite3.Error):
            # _state reports the interruption once the original record is readable.
            return

    async def _work(self, row, route, packet):
        key = row["id"]
        # Sequential execution stops spending on first failure. No opinion enters a peer's request.
        opinions = []
        for role in evidence.ROLES:
            opinions.append(await _call(self.chat, route, key, role, packet))
            row = _save(self.store, key, row, progress=len(opinions))
        checks = evidence.checks(packet, opinions)
        risk = await _call(self.chat, route, key, "risk", packet, opinions, checks)
        _save(self.store, key, row, status="ready", progress=5,
              result={"opinions": opinions, "checks": checks, "risk": risk})

    def cancel(self, key):
        row = self.get(key)
        if row["status"] == "cancelled":
            return _public(self.store, row)
        if row["status"] != "running" or key not in self.active:
            raise Conflict("当前评审无法停止，请刷新后核对")
        row = _save(self.store, key, row, status="cancelled")
        self.active[key][1].cancel()
        return _public(self.store, row)

    def confirm(self, key, body):
        if not body.authorized:
            raise ValueError("请先核对评审结果并确认决定")
        check_research_text(body.note)
        row = self.get(key)
        item = _public(self.store, row)
        decision = {"decision": body.decision, "note": body.note}
        if (row["status"] == "confirmed" and row["confirmed_digest"] == body.digest
                and all(row["confirmation"][k] == v for k, v in decision.items())):
            return item
        if row["status"] != "ready" or body.digest != row["digest"]:
            raise Conflict("评审尚未完成、已经确认或版本不符，请刷新后核对")
        saved = _save(self.store, key, row, status="confirmed", confirmation=decision,
                      confirmed_digest=body.digest)
        return _public(self.store, saved)


def register(app, panel):
    @app.get("/api/reviews")
    async def reviews():
        rows = panel.store.snapshot("reviews")["reviews"]
        now = _local(records.now())
        visible = [r for r in rows if _local(r["updated"]) <= now]
        return [_public(panel.store, panel._state(r, r["id"]), summary=True)
                for r in sorted(visible, key=lambda r: r["updated"], reverse=True)]

    @app.get("/api/reviews/{key}")
    async def detail(key: Key):
        return _public(panel.store, panel.get(key))

    @app.post("/api/reviews")
    async def start(body: Start):
        return panel.start(body)

    @app.post("/api/reviews/{key}/cancel")
    async def cancel(key: Key, body: Input):
        return panel.cancel(key)

    @app.post("/api/reviews/{key}/confirm")
    async def confirm(key: Key, body: Confirm):
        return panel.confirm(key, body)
