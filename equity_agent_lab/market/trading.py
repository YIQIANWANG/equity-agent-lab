"""Shanghai time and regular A-share auction sessions, using the SZSE calendar."""

from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, time, timedelta

from .common import SHANGHAI, DataError, fetch_json


def _month(first: date) -> set[date]:
    month = first.strftime("%Y-%m")
    response = fetch_json(
        "https://www.szse.cn/api/report/exchange/onepersistenthour/monthList",
        params={"month": month}, referer="https://www.szse.cn/market/index.html",
    )
    rows = response.get("data") if isinstance(response, dict) else None
    days = monthrange(first.year, first.month)[1]
    error = DataError(f"深交所 {month} 交易日历不可用或不完整")
    if not isinstance(rows, list) or len(rows) != days:
        raise error

    expected = {first + timedelta(days=i) for i in range(days)}
    sessions = set()
    for row in rows:
        try:
            day = date.fromisoformat(row["jyrq"])
            flag = row["jybz"]
        except (TypeError, ValueError, KeyError):
            raise error from None
        if day not in expected or flag not in ("0", "1"):
            raise error
        expected.remove(day)
        if flag == "1":
            if day.weekday() >= 5:
                raise error
            sessions.add(day)
    return sessions


def trading_days(start: date, end: date) -> set[date]:
    """Include both endpoints. Never invent sessions from weekdays on failure."""
    first = start.replace(day=1)
    result = set()
    while first <= end:
        result.update(d for d in _month(first) if start <= d <= end)
        first = (first + timedelta(days=31)).replace(day=1)
    return result


def session(now: datetime | None = None) -> tuple[str, datetime, datetime]:
    """Return session, reference and check time, accounting for calendar request latency."""
    if now is not None:
        if now.utcoffset() is None:
            raise DataError("行情时钟须包含时区")
        now = now.astimezone(SHANGHAI)
    started = now or datetime.now(SHANGHAI)
    today = started.date()
    sessions = _month(today.replace(day=1))
    earlier = {d for d in sessions if d < today}
    if not earlier and (today not in sessions or started.time() < time(9, 15)):
        previous = today.replace(day=1) - timedelta(days=1)
        earlier = _month(previous.replace(day=1))
    now = now or datetime.now(SHANGHAI)
    if now.date() != today:
        raise DataError("查询期间已跨交易日期，请重新查询")
    clock = now.time()
    if today not in sessions or clock < time(9, 15):
        if not earlier:
            raise DataError("无法确认上一交易日")
        stage = "pre_open" if today in sessions else "closed"
        return stage, datetime.combine(max(earlier), time(15), SHANGHAI), now
    if clock < time(9, 25):
        return "opening_auction", now, now
    if clock < time(9, 30):
        return "opening_break", datetime.combine(today, time(9, 25), SHANGHAI), now
    if time(11, 30) <= clock < time(13):
        return "lunch_break", datetime.combine(today, time(11, 30), SHANGHAI), now
    if clock < time(14, 57):
        return "trading", now, now
    if clock < time(15):
        return "closing_auction", now, now
    return "post_close", datetime.combine(today, time(15), SHANGHAI), now
