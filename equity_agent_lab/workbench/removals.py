"""Remove current research items without rewriting immutable evidence or archived briefs."""
from typing import Literal

from pydantic import Field, StrictBool

from . import calendar_view, opinions, theses
from .store import Conflict
from .theses import Input, Key


class Removal(Input):
    confirmed: StrictBool
    updated: str = Field(min_length=1, max_length=64)


Source = Literal["thesis", "viewpoint", "event", "review", "deadline"]
TABLE = {"thesis": "theses", "viewpoint": "viewpoints", "event": "events",
         "review": "theses", "deadline": "deadlines"}


def _remove(tx, service, panel, kind, key, body):
    if not body.confirmed:
        raise ValueError("请先确认删除")
    table = TABLE[kind]
    row = tx.find(table, key)
    if not row or row["updated"] != body.updated:
        raise Conflict("记录已变化或已删除，请刷新后重试")
    if kind == "viewpoint":
        if row["status"] == "running" or key in service.active or key in service.checking:
            raise Conflict("评审或核验尚未结束，请稍后重试")
        deadline = tx.find("deadlines", calendar_view.deadline_id("viewpoint", key))
        if deadline:
            tx.erase("deadlines", deadline["id"], deadline["rev"])
        opinions.erase_steps(tx, key)
        tx.erase(table, key, row["rev"])
        # Retried requests must never recreate or charge for a deleted review.
        tx.put("deleted_viewpoints", key, {})
    elif kind == "deadline":
        tx.erase(table, key, row["rev"])
        if row["kind"] == "viewpoint":
            tx.put("deleted_deadlines", key, {})
    elif kind == "event":
        theses.require_active(tx, row["thesis_id"])
        tx.put("deleted_events", key, {})
    else:
        thesis = theses.require_active(tx, key)
        if kind == "review":
            tx.put("deleted_reminders", key, {})
        else:
            series = thesis["series_id"]
            versions = [r for r in tx.all("theses") if r["series_id"] == series]
            if any(r["version"] > thesis["version"] for r in versions):
                raise Conflict("已有新版本，请从最新版本确认删除")
            ids = {r["id"] for r in versions}
            if any(tx.get("reviews", ref)["thesis_id"] in ids for ref in panel.active):
                raise Conflict("该论点正在评审，请结束后再删除")
            tx.put("deleted_theses", series, {})


def register(app, service, panel):
    @app.post("/api/research/{kind}/{key}/delete")
    async def remove(kind: Source, key: Key, body: Removal):
        with service.store.atomic() as tx:
            _remove(tx, service, panel, kind, key, body)
        return {"removed": True}
