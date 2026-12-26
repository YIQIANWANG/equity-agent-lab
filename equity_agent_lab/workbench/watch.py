"""Versioned watch notes, live quotes and manually saved indicator snapshots."""
from __future__ import annotations

import math
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .. import market
from ..backtest.data import fingerprint
from ..market.lookup import lookup
from . import stock_research
from .store import Conflict

Key = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Text = Annotated[str, Field(min_length=1, max_length=2000)]
Metric = Literal["price", "change_pct", "volume_lots", "high", "low"]
SnapshotKind = Literal["fundamental", "technical"]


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


class Indicator(BaseModel):
    label: Text
    value: Text


SNAPSHOT_SOURCES = {"tencent", "eastmoney", "eastmoney / tencent", "eastmoney / sina"}


class Indicators(BaseModel):
    """Only this projection of the provider results belongs in a watch snapshot."""
    as_of: Text
    source: Text
    values: list[Indicator] = Field(min_length=1)
    warnings: list[Text]

    @field_validator("source")
    @classmethod
    def check_source(cls, value):
        if value not in SNAPSHOT_SOURCES:
            raise ValueError("快照来源不可用")
        return value


Group = Annotated[str, Field(min_length=1, max_length=32)]
ConfirmedSymbols = Annotated[list[Annotated[str, Field(pattern=r"^[0-9]{6}\.(SH|SZ)$")]],
                             Field(min_length=1, max_length=30)]
METRICS = ["price", "change_pct", "volume_lots", "high", "low"]


class Groups(Input):
    groups: list[Group] = Field(default_factory=list, max_length=32)

    @field_validator("groups")
    @classmethod
    def valid(cls, groups):
        if (len(set(groups)) != len(groups)
                or any(g in ("全部", "未分组") or not g.isprintable() or re.search("[,，]", g) for g in groups)):
            raise ValueError("自选分组重复、保留或无效")
        return groups


class Quick(Groups):
    symbol: str = Field(min_length=1, max_length=16)


class Regroup(Groups, Revision):
    groups: list[Group] = Field(max_length=32)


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


def _quote(row, *, board_row=False):
    try:
        snapshot = market.get_quote(row["symbol"])
        if (snapshot["kind"] != "quote" or snapshot["symbol"] != row["symbol"]
                or snapshot["source"] not in ("tencent", "sina")
                or snapshot["freshness"] not in ("recent", "last_session")
                or not isinstance(snapshot["warnings"], list)
                or not all(isinstance(w, str) for w in snapshot["warnings"])):
            raise ValueError
        data = snapshot["data"]
        for stamp in (data["quote_time"], snapshot["fetched_at"]):
            if datetime.fromisoformat(stamp).utcoffset() is None:
                raise ValueError
        values = {key: data[key] for key in (METRICS if board_row else row["metrics"])}
        for metric, value in values.items():
            if (type(value) not in (int, float) or not math.isfinite(value)
                    or metric in ("price", "high", "low") and value <= 0
                    or metric == "volume_lots" and value < 0):
                raise ValueError
        if board_row:
            stamp = datetime.fromisoformat(data["quote_time"]).astimezone(market.SHANGHAI)
            if not values["low"] <= values["price"] <= values["high"]:
                raise ValueError
            reference = datetime.fromisoformat(snapshot["reference_at"]).astimezone(market.SHANGHAI)
            if stamp.date() != reference.date():
                raise ValueError
            name = data.get("name", "")
            return (name if re.fullmatch(r"[\w*ＡＢ－-]{1,24}", name) else "",
                    dict(values, quote_time=stamp.isoformat(), source=snapshot["source"]),
                    snapshot["warnings"])
        return {"source": snapshot["source"], "quote_time": data["quote_time"],
                "fetched_at": snapshot["fetched_at"], "values": values,
                "freshness": snapshot["freshness"], "warnings": snapshot["warnings"]}
    except (KeyError, ValueError, TypeError, ArithmeticError, OSError):
        raise ValueError("快照不可用或字段校验失败，未更新行情") from None


def create_watch(store, body):
    values = body.model_dump()
    symbol = body.symbol
    if isinstance(body, Quick):
        if re.search(r"[一-鿿]", symbol):
            matches = [r["symbol"] for r in lookup(symbol) if r["name"] == symbol]
            if len(matches) != 1:
                raise ValueError("无法匹配唯一股票简称，请输入证券代码")
            symbol = matches[0]
        values.update(reason="", invalid_if="", metrics=METRICS)
    code = market.parse_symbol(symbol).canonical
    key = fingerprint(["watch", code])
    previous = store.find("watch", key)
    if previous and not previous.get("deleted"):
        raise Conflict("该股票已在自选中")
    record = {**values, "symbol": code, "events": []}
    return store.put("watch", key, record, rev=previous["rev"] if previous else 0)


def group_members(store, group, *, confirmed=None):
    members = sorted(r["symbol"] for r in store.all("watch") if not r.get("deleted") and
                     (group == "全部" or group in r.get("groups", []) or
                      (group == "未分组" and not r.get("groups"))))
    if confirmed is not None and sorted(confirmed) != members:
        if len(confirmed) != len(set(confirmed)):
            raise ValueError("确认的名单包含重复股票")
        added = sorted(set(members) - set(confirmed))
        removed = sorted(set(confirmed) - set(members))
        changes = [label + " " + "、".join(codes[:5]) + (f" 等 {len(codes)} 只" if len(codes) > 5 else "")
                   for label, codes in (("新增", added), ("移除", removed)) if codes]
        raise Conflict("自选名单已变化，" + "，".join(changes) + "。请刷新名单后重新确认。")
    if not members:
        raise ValueError("自选组不存在或已没有股票")
    return members


def _board_row(item):
    result = {k: item[k] for k in ("id", "rev", "symbol")}
    result.update(groups=item.get("groups", []), name="", quote=None)
    try:
        result["name"], result["quote"], warnings = _quote(item, board_row=True)
        return result, warnings
    except ValueError:
        result["error"] = "行情不可用或已过期"
        return result, []


def board(store):
    items = [r for r in store.all("watch") if not r.get("deleted")]
    rows, warnings = [], []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for row, issues in pool.map(_board_row, items):
            rows.append(row)
            warnings.extend(issues)
    quotes = [r for r in rows if r["quote"]]
    day = max((r["quote"]["quote_time"][:10] for r in quotes), default="")
    for row in quotes:
        if row["quote"]["quote_time"][:10] != day:
            row.update(quote=None, error="非同日行情，已排除")
    if day and day != datetime.now(market.SHANGHAI).date().isoformat():
        warnings.append("盘前或休市，按最近可用交易日展示。")
    leaders = sorted((r for r in rows if r["quote"]),
                     key=lambda r: (-r["quote"]["change_pct"], r["symbol"]))[:3]
    return {"rows": rows, "leaders": leaders, "as_of": day, "warnings": list(dict.fromkeys(warnings))}


def snapshot(symbol, kind):
    if kind not in ("fundamental", "technical"):
        raise ValueError("请选择基本面或技术面快照")
    technical = kind == "technical"
    if technical:
        now = datetime.now(market.SHANGHAI)
        first = now.date() - timedelta(days=119)
        last = stock_research._closed(now.date(), now)
        data = stock_research._checked(lambda: stock_research._trend(symbol, first, last, include_volume=True))
    else:
        request = stock_research.Research(symbol=symbol, scope="valuation")
        parts = stock_research.research(request)["sections"]
        data = parts["financials"]
    if data["status"] == "unavailable":
        raise ValueError("资料不足或来源校验失败，暂时无法生成快照")
    values = []

    def add(label, value, unit=""):
        if value is not None:
            text = f"{value:.2f}" if type(value) in (float, int) else str(value)
            values.append({"label": label, "value": text + unit})

    warnings = list(data["warnings"])
    source = data["source"]
    if technical:
        as_of = data["end"]
        add("收盘价", data["last_close"], " 元")
        for n in (5, 20, 60):
            add(f"MA{n}", data.get(f"ma{n}"), " 元")
        ma = data.get("ma20")
        if ma is not None:
            add("相对 MA20", (data["last_close"] / ma - 1) * 100, "%")
        add("成交量", data.get("volume_lots"), " 手")
        add("成交量 / 前五日均量", data.get("volume_ratio"), " 倍")
        add("区间起点", data["start"])
        add("区间涨跌幅", data["return_pct"], "%")
        add("最大回撤", data["max_drawdown_pct"], "%")
        warnings.append(data["basis"])
    else:
        current = data["current"]
        as_of = current["notice_date"]
        add("报告期", current["period"])
        add("披露日期", current["notice_date"])
        add("更新日期", current["update_date"])
        for key, label in (("revenue", "营业总收入"), ("net_profit_parent", "归母净利润")):
            add(label, current.get(key), " 元")
            add(label + "同比", data["yoy"].get(key + "_pct"), "%")
        add("加权 ROE", current.get("weighted_roe_pct"), "%")
        add("基本每股收益", current.get("basic_eps"), " 元")
        pe = parts["valuation"]
        if pe.get("static_pe") is not None:
            add("静态市盈率", pe["static_pe"], " 倍")
            add("估值年报", pe["annual_period"])
            add("报价时间", pe["quote_time"])
            source += " / " + parts["quote"]["source"]
        warnings.extend(data["gaps"] + parts["quote"]["warnings"] + pe["warnings"])
    return {"as_of": as_of, "source": source, "values": values, "warnings": list(dict.fromkeys(warnings))}


def register(app, store):
    def current(key, rev, db=store):
        row = get_watch(db, key)
        if rev is not None and row["rev"] != rev:
            raise Conflict("自选项已更新，请刷新后重试")
        return row

    @app.get("/api/watch")
    def items():
        return [r for r in store.all("watch") if not r.get("deleted")]

    @app.post("/api/watch")
    def create(body: Create):
        return create_watch(store, body)

    @app.post("/api/watch/quick")
    def quick(body: Quick):
        return create_watch(store, body)

    @app.post("/api/watch/{key}/groups")
    def regroup(key: Key, body: Regroup):
        return store.put("watch", key, dict(current(key, body.rev), groups=body.groups), rev=body.rev)

    @app.get("/api/watch/board")
    def list_board():
        return board(store)

    @app.get("/api/watch/{key}/snapshot")
    def saved(key: Key, kind: SnapshotKind, rev: int | None = None):
        row = current(key, rev)
        record = store.find("watch_snapshots", key + "/" + kind)
        current(key, row["rev"])
        return record if record and not record.get("deleted") and record.get("source") in SNAPSHOT_SOURCES else None

    @app.post("/api/watch/{key}/snapshot")
    def refresh(key: Key, kind: SnapshotKind, body: Revision):
        row = current(key, body.rev)
        target = key + "/" + kind
        previous = store.find("watch_snapshots", target)
        # Keep network I/O outside SQLite. Both the watch and this specific snapshot
        # must still be current when the result arrives.
        result = snapshot(row["symbol"], kind)
        try:
            data = Indicators.model_validate(result).model_dump()
        except ValueError:
            raise ValueError("快照指标校验失败，未保存") from None
        with store.atomic() as tx:
            current(key, body.rev, tx)
            return tx.put("watch_snapshots", target, data, rev=previous["rev"] if previous else 0)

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
        with store.atomic() as tx:
            current(key, body.rev, tx)
            # Preserve CAS generations without carrying data over to a re-added stock.
            for kind in ("fundamental", "technical"):
                target = key + "/" + kind
                previous = tx.find("watch_snapshots", target)
                if previous and not previous.get("deleted"):
                    tx.put("watch_snapshots", target, {"deleted": True}, rev=previous["rev"])
            return tx.put("watch", key, {"deleted": True}, rev=body.rev)

    @app.get("/api/watch/{key}/quote")
    def quote(key: Key):
        row = get_watch(store, key)
        result = _quote(row)
        current(key, row["rev"])
        return result
