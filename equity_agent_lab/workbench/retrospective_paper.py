"""Attribute settled attempts to signals inside a thesis's close-to-close window."""
from collections import Counter
from datetime import datetime, time
from math import isfinite

from ..backtest.data import _day, fingerprint
from ..market import SHANGHAI
from .paper import _CLOSE
from .pool_links import _account, _INVALID


_BLOCKED = {"suspended": "停牌", "no_volume": "零成交量"}
_REJECTED = {
    "buy": {"limit_up": "涨停", "insufficient_cash": "资金不足", "already_in_position": "已有持仓"},
    "sell": {"limit_down": "跌停", "insufficient_cash": "资金不足", "t_plus_one": "T+1 限制",
             "no_position": "无持仓"},
}


def _local(stamp):
    if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
        raise ValueError("模拟时钟须包含时区")
    return stamp.astimezone(SHANGHAI)


def _eligible(store, row, key, symbol, started, now):
    activated = _local(datetime.fromisoformat(row["activated_at"]))
    saved = _local(datetime.fromisoformat(row["updated"]))
    if (row["id"] != key or row["symbol"] != symbol or not row["as_of"]
            or not activated <= started <= now or saved > now
            or datetime.combine(_day(row["as_of"]), _CLOSE, SHANGHAI) > saved):
        raise ValueError
    # Reuse the pool's read-only identity, source, settlement and strategy binding checks.
    _account(store, {"symbol": symbol, "strategy": None}, key, row, now)
    version = store.get("strategies", row["strategy_id"])
    if _local(datetime.fromisoformat(version["updated"])) > activated:
        raise ValueError
    return version["definition"].get("execution", {}).get("on_blocked") == "cancel"


def options(store, symbol, started, now):
    if not symbol:
        return []
    started, now = _local(started), _local(now)
    items = []
    for row in store.snapshot("paper")["paper"]:
        try:
            _eligible(store, row, row["id"], symbol, started, now)
            items.append({k: row[k] for k in ("id", "name", "version")})
        except _INVALID:
            continue
    return sorted(items, key=lambda item: (item["name"], -item["version"]))


def _attempt(order, point, pending, row, shares, cancel):
    if ((order["signal_date"], order["side"]) != pending or order["symbol"] != row["symbol"]
            or order["shares_after"] != point["shares"] or order["cash_after"] != point["cash"]
            or type(order["quantity"]) is not int):
        raise ValueError
    status, reason = order["status"], order["reason"]
    if status == "filled":
        expected = point["shares"] if order["side"] == "buy" else shares
        price = order["price"]
        if (reason is not None or expected <= 0 or order["quantity"] != expected
                or order["side"] == "sell" and point["shares"]
                or type(price) not in (int, float) or not isfinite(price) or price <= 0):
            raise ValueError
        return None
    if order["quantity"] or order["price"] is not None or shares != point["shares"]:
        raise ValueError
    if status == "rejected":
        return _REJECTED[order["side"]][reason]
    if status != ("cancelled" if cancel else "deferred") or point["signal"] is not None:
        raise ValueError
    return _BLOCKED[reason]


def _window(row, dates, cancel):
    first, end = dates[0], dates[-1]
    curve = [p for p in row["curve"] if p["date"] <= end]
    days = [p["date"] for p in curve]
    if (days != sorted(set(days)) or days[0] < row["start"] or days[-1] > row["as_of"]
            or [day for day in days if day >= first] != dates):
        raise ValueError
    orders = [o for o in row["orders"] if o["date"] <= end]
    by_date = {o["date"]: o for o in orders}
    if len(by_date) != len(orders) or list(by_date) != [d for d in days if d in by_date]:
        raise ValueError

    # Rebuild open attempts before close signals. An older signal can settle in
    # the window, but it cannot count as an execution of this thesis.
    pending, shares = None, 0
    signals, attempts = [], []
    counts, reasons = Counter(), Counter()
    for point in curve:
        day, signal = point["date"], point["signal"]
        order = by_date.get(day)
        if (order is None) != (pending is None) or type(point["shares"]) is not int or point["shares"] < 0:
            raise ValueError
        if pending:
            reason = _attempt(order, point, pending, row, shares, cancel)
            status = order["status"]
            if pending[0] >= first:
                attempts.append(order)
                counts[status] += 1
                if reason:
                    reasons[status, reason] += 1
            if status != "deferred":
                pending = None
        elif shares != point["shares"]:
            raise ValueError
        shares = point["shares"]
        if signal is not None:
            if signal != ("sell" if shares else "buy"):
                raise ValueError
            pending = day, signal
            if day >= first:
                signals.append(pending)
    # Current pending may refer to a much later settlement. Only compare it
    # when the ledger itself ends exactly on the requested close.
    if row["as_of"] == end:
        live = row["pending"]
        if pending != ((live["signal_date"], live["side"]) if live is not None else None):
            raise ValueError
    digest = fingerprint([row["id"], row["strategy_sha256"], row["source"], dates, signals, attempts])
    return dict(id=row["id"], name=row["name"], version=row["version"], signals=len(signals),
                filled=counts["filled"], rejected=counts["rejected"], deferred=counts["deferred"],
                cancelled=counts["cancelled"], pending=pending is not None and pending[0] >= first,
                reasons=[dict(status=s, reason=r, count=n) for (s, r), n in sorted(reasons.items())],
                input_sha256=digest)


def summarize(store, key, symbol, started, now, dates, synthetic):
    try:
        started, now = _local(started), _local(now)
        row = store.get("paper", key)
        cancel = _eligible(store, row, key, symbol, started, now)
        if (len(dates) < 2 or (row["source"] == "synthetic") is not synthetic
                or datetime.combine(_day(dates[0]), time(15), SHANGHAI) <= started):
            raise ValueError
        return _window(row, dates, cancel)
    except _INVALID:
        raise ValueError("模拟账户不匹配、账簿不一致或尚未结算完整复盘区间") from None
