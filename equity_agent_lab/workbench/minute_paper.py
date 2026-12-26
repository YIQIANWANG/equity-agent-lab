"""Paper portfolios. Only committed fills, reduced indicators and input digests persist."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from pydantic import Field

from .. import market
from ..backtest import intraday
from ..backtest.data import fingerprint
from ..market.minutes import bar_ends
from . import minute_feed, minute_strategies, watch
from .store import Conflict

_KIND = "minute_paper"
_DAY = timedelta(days=1)


class Activation(watch.Input):
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    group: watch.Group
    confirmed_symbols: watch.ConfirmedSymbols
    strategy_id: watch.Key
    cash: float = Field(gt=0, le=10**12, allow_inf_nan=False)
    authorized: bool


def _digest(row):
    return fingerprint({k: v for k, v in row.items() if k not in ("rev", "digest", "updated")})


def checked(row):
    if _digest(row) != row["digest"]:
        raise ValueError("分钟模拟账户指纹不一致")
    return row


def _save(store, row):
    return store.put(_KIND, row["id"], dict(row, digest=_digest(row)), row.get("rev", 0))


def _local(now):
    if now.utcoffset() is None:
        raise ValueError("模拟时钟需要时区")
    return now.astimezone(market.SHANGHAI)


def create(store, body, now):
    if not body.authorized:
        raise ValueError("请明确授权启用此模拟账户")
    key = fingerprint([_KIND, body.request_id])
    # The account already stores the frozen symbols. Keep old request signatures valid.
    signature = fingerprint(body.model_dump(exclude={"confirmed_symbols"}))
    with store.atomic() as tx:
        old = tx.find(_KIND, key)
        if old:
            if checked(old)["signature"] != signature or old["symbols"] != sorted(body.confirmed_symbols):
                raise Conflict("模拟请求编号已绑定其他参数")
            return old
        symbols = watch.group_members(tx, body.group, confirmed=body.confirmed_symbols)
        if len(symbols) > 30:
            raise ValueError("单个账户最多 30 只股票")
        spec = minute_strategies.strategy(tx, body.strategy_id)
        return _save(tx, {"id": key, "signature": signature, "group": body.group, "symbols": symbols,
                          "strategy": spec, "cash": body.cash, "started_at": _local(now).isoformat(),
                          "stopped_at": None, "state": intraday.initial(symbols, body.cash),
                          "checked_through": None, "pending_digest": None, "warnings": [], "days": [], "orders": []})


def stop(store, key, rev, now):
    row = checked(store.get(_KIND, key))
    if row["stopped_at"]:
        return row
    if row["rev"] != rev:
        raise Conflict("模拟账户已更新，请重新核对")
    end = _local(now)
    if end < datetime.fromisoformat(row["state"]["last_time"] or row["started_at"]):
        raise ValueError("当前时间早于模拟进度")
    return _save(store, dict(row, stopped_at=end.isoformat()))


def _times(row, day):
    start = datetime.fromisoformat(row["started_at"])
    stop_at = datetime.fromisoformat(row["stopped_at"]) if row["stopped_at"] else None
    period = row["strategy"]["interval"]
    first_end = start + timedelta(minutes=period)
    return (t for t in bar_ends(day, period) if t >= first_end and (not stop_at or t <= stop_at))


def eligible(row, day):
    """Whether this account is in scope on the given exchange session."""
    return day.weekday() < 5 and next(_times(row, day), None) is not None


def _window(row, now):
    first = (date.fromisoformat(row["checked_through"]) + _DAY if row["checked_through"]
             else datetime.fromisoformat(row["started_at"]).date())
    last = min(now.date(), datetime.fromisoformat(row["stopped_at"]).date()) if row["stopped_at"] else now.date()
    if (last - first).days > 366:
        raise ValueError("长时间未更新，已超过分钟数据的补算范围")
    return first, last


def due(row, now):
    """Cheap time-only guard. Confirmed holidays are skipped without polling a feed."""
    now = _local(now)
    first, last = _window(row, now)
    previous = row["state"]["last_time"]
    if row["pending_digest"] and now >= datetime.combine(first, time(15, 30), market.SHANGHAI):
        return True
    while first <= last:
        if first.weekday() < 5 and any(t <= now and (not previous or t.isoformat() > previous)
                                       for t in _times(row, first)):
            return True
        first += _DAY
    return False


def _apply(row, frames, settled):
    day = frames[0]["time"][:10]
    last = row["state"]["last_time"]
    if row["pending_digest"]:
        prefix = [f for f in frames if f["time"] <= last]
        if not prefix or prefix[-1]["time"] != last or fingerprint(prefix) != row["pending_digest"]:
            raise ValueError("已处理的分钟数据发生修订，暂停补算并保留原检查点")
    unseen = [f for f in frames if not last or f["time"] > last]
    replay = intraday.advance(row["state"], row["strategy"], unseen)
    row["state"] = replay["state"]
    row["orders"].extend(replay["orders"])
    digest = fingerprint(frames)
    row["pending_digest"] = None if settled else digest
    if settled:
        opening = row["days"][-1]["equity"] if row["days"] else row["cash"]
        equity = row["state"]["equity"]
        profit = Decimal(str(equity)) - Decimal(str(opening))
        row["days"].append({"date": day, "opening": opening, "equity": equity, "profit": float(profit),
                            "return_pct": round(float(profit * 100 / Decimal(str(opening))), 8),
                            "digest": digest})


def advance(store, key, now):
    row = checked(store.get(_KIND, key))
    now = _local(now)
    if not due(row, now):
        return row
    first, last = _window(row, now)
    sessions = market.trading_days(first, last)
    expected = {d: [t.isoformat() for t in _times(row, d) if t <= now]
                for d in sorted(sessions) if first <= d <= last}
    expected = {d: times for d, times in expected.items() if times}
    if row["pending_digest"] and first not in expected:
        raise ValueError("交易日历与已有分钟记录不一致")
    if expected:
        interval = row["strategy"]["interval"]
        batches, warnings = minute_feed.load(row["symbols"], set(expected), [interval], now)
        frames = batches[interval]
        if [f["time"] for f in frames] != [t.isoformat() for d in expected for t in bar_ends(d, interval) if t <= now]:
            raise ValueError("分钟数据未覆盖完整交易区间，未推进账户")
        by_time = {f["time"]: f for f in frames}
        for day, times in expected.items():
            settled = now >= datetime.combine(day, time(15, 30), market.SHANGHAI)
            _apply(row, [by_time[t] for t in times], settled)
        row["warnings"] = warnings
    through = last
    if last in sessions and now < datetime.combine(last, time(15, 30), market.SHANGHAI):
        through -= _DAY
    if through >= first:
        row["checked_through"] = through.isoformat()
    # Server shutdown, concurrent manual runs and stops cannot partially advance a day.
    return _save(store, row)
