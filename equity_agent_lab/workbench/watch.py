"""Versioned watch notes. Quote projections are request-local only."""
import math
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .. import market
from ..backtest.data import fingerprint
from .store import Conflict


Key = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Text = Annotated[str, Field(min_length=1, max_length=2000)]
Metric = Literal["price", "change_pct", "volume_lots", "high", "low"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class Definition(Input):
    reason: Text
    metrics: list[Metric] = Field(min_length=1, max_length=5)
    invalid_if: Text

    @field_validator("metrics")
    @classmethod
    def unique(cls, metrics):
        if len(set(metrics)) != len(metrics):
            raise ValueError("关注指标不能重复")
        return metrics


class Create(Definition):
    symbol: str = Field(min_length=1, max_length=16)


class Revision(Input):
    rev: int = Field(gt=0)


class Update(Definition, Revision):
    pass


class Event(Revision):
    date: str
    note: Text
    source: Text


def get_watch(store, key):
    row = store.get("watch", key)
    if row.get("deleted"):
        raise ValueError("自选项已删除")
    return row


def _quote(row):
    try:
        snapshot = market.get_quote(row["symbol"])
        if (snapshot["kind"] != "quote" or snapshot["symbol"] != row["symbol"]
                or snapshot["source"] not in ("tencent", "sina", "synthetic")
                or snapshot["freshness"] not in ("recent", "last_session")
                or not isinstance(snapshot["warnings"], list)
                or not all(isinstance(w, str) for w in snapshot["warnings"])):
            raise ValueError
        data = snapshot["data"]
        for stamp in (data["quote_time"], snapshot["fetched_at"]):
            if datetime.fromisoformat(stamp).utcoffset() is None:
                raise ValueError
        values = {key: data[key] for key in row["metrics"]}
        for metric, value in values.items():
            if (type(value) not in (int, float) or not math.isfinite(value)
                    or metric in ("price", "high", "low") and value <= 0
                    or metric == "volume_lots" and value < 0):
                raise ValueError
        return {"source": snapshot["source"], "quote_time": data["quote_time"],
                "fetched_at": snapshot["fetched_at"], "values": values,
                "freshness": snapshot["freshness"], "warnings": snapshot["warnings"]}
    except (KeyError, ValueError, TypeError, ArithmeticError, OSError):
        raise ValueError("快照不可用或字段校验失败，未更新行情") from None


def create_watch(store, body: Create):
    code = market.parse_symbol(body.symbol).canonical
    key = fingerprint(["watch", code])
    previous = store.find("watch", key)
    if previous and not previous.get("deleted"):
        raise Conflict("该股票已在自选中")
    record = {**body.model_dump(), "symbol": code, "events": []}
    return store.put("watch", key, record, rev=previous["rev"] if previous else 0)


def register(app, store):
    def current(key, rev):
        row = get_watch(store, key)
        if row["rev"] != rev:
            raise Conflict("自选项已更新，请刷新后重试")
        return row

    @app.get("/api/watch")
    def items():
        return [r for r in store.all("watch") if not r.get("deleted")]

    @app.post("/api/watch")
    def create(body: Create):
        return create_watch(store, body)

    @app.post("/api/watch/{key}/update")
    def update(key: Key, body: Update):
        row = current(key, body.rev)
        return store.put("watch", key, {**row, **body.model_dump()}, rev=body.rev)

    @app.post("/api/watch/{key}/events")
    def add_event(key: Key, body: Event):
        row = current(key, body.rev)
        market._day(body.date)
        row["events"].append(body.model_dump(exclude={"rev"}))
        row["events"].sort(key=lambda event: event["date"], reverse=True)
        return store.put("watch", key, row, rev=body.rev)

    @app.post("/api/watch/{key}/delete")
    def delete(key: Key, body: Revision):
        current(key, body.rev)
        # Preserve the CAS generation across deletion without retaining user notes.
        return store.put("watch", key, {"deleted": True}, rev=body.rev)

    @app.get("/api/watch/{key}/quote")
    def quote(key: Key):
        row = get_watch(store, key)
        result = _quote(row)
        current(key, row["rev"])
        return result
