"""On-demand data for mainland Chinese equities. No local market data cache."""
from __future__ import annotations

from datetime import date, datetime, time

from . import disclosures, history, quotes
from .benchmark import get_benchmark
from .common import SHANGHAI, DataError, Symbol, parse_symbol
from .trading import trading_days

__all__ = ["DataError", "get_announcements", "get_benchmark", "get_financials", "get_history", "get_quote"]


def _result(kind: str, symbol: Symbol, payload: dict) -> dict:
    return {
        "kind": kind, "symbol": symbol.canonical, "market": symbol.exchange, "currency": "CNY",
        "timezone": SHANGHAI.key, "fetched_at": datetime.now(SHANGHAI).isoformat(timespec="seconds"),
        **payload,
    }


def _day(text: str) -> date:
    try:
        value = date.fromisoformat(text)
        if value.isoformat() != text:
            raise ValueError
    except (TypeError, ValueError):
        raise DataError("请按 YYYY-MM-DD 输入有效日期") from None
    if value > datetime.now(SHANGHAI).date():
        raise DataError("查询日期不能晚于上海本地今天")
    return value


def _interval(start: str, end: str) -> tuple[date, date]:
    first, last = _day(start), _day(end)
    if first > last:
        raise DataError("起始日期不能晚于结束日期")
    return first, last


def get_quote(symbol: str) -> dict:
    security = parse_symbol(symbol)
    return _result("quote", security, quotes.quote(security))


def get_history(symbol: str, start: str, end: str, adjustment: str = "none", *,
                sessions: set[date] | None = None) -> dict:
    """Only closed daily observations. Missing sessions remain visible in JSON."""
    security = parse_symbol(symbol)
    first, last = _interval(start, end)
    if first < date(1990, 12, 19) or adjustment not in ("none", "forward", "backward"):
        raise DataError("日线日期范围或复权方式无效")
    now = datetime.now(SHANGHAI)
    # A batch may reuse the same verified in-memory exchange calendar across all symbols.
    if sessions is None:
        expected = trading_days(first, last)
    else:
        if not isinstance(sessions, (set, frozenset)) or any(
                type(d) is not date or d.weekday() >= 5 for d in sessions):
            raise DataError("交易日历格式无效")
        expected = {d for d in sessions if first <= d <= last}
    if not expected:
        raise DataError("指定区间没有交易日")
    if now.date() in expected and now.time() < time(15, 30):
        raise DataError("当日日线尚未完成，请缩短区间或查询快照")
    result = history.history(security, min(expected), max(expected), adjustment)
    actual = {date.fromisoformat(item["date"]) for item in result["data"]}
    if actual - expected:
        raise DataError("存在交易日历之外的日线，请核实来源")
    missing = sorted(day.isoformat() for day in expected - actual)
    if missing:
        result["warnings"].append(
            f"缺少 {len(missing)} 个交易日，需核实停牌、上市区间或数据源缺口，未补值。"
        )
    result.update(start=start, end=end, calendar="szse", missing_dates=missing)
    return _result("history", security, result)


def get_financials(symbol: str, period: str, as_of: str | None = None) -> dict:
    security = parse_symbol(symbol)
    cutoff = _day(as_of) if as_of is not None else datetime.now(SHANGHAI).date()
    return _result("financials", security, disclosures.financials(security, _day(period), cutoff))


def get_announcements(symbol: str, start: str, end: str, keyword: str = "") -> dict:
    security = parse_symbol(symbol)
    first, last = _interval(start, end)
    return _result("announcements", security, disclosures.announcements(security, first, last, keyword))
