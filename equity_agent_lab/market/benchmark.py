"""Price-index closes from CSI. Never substitute equity quotes for an index."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from math import isfinite

from .common import SHANGHAI, DataError, fetch_json
from .trading import trading_days

BENCHMARKS = {
    "000300.SH": "沪深300",
    "000905.SH": "中证500",
    "000852.SH": "中证1000",
    "000001.SH": "上证综指",
}
_URL = "https://www.csindex.com.cn/csindex-home/perf/index-perf"


def _window(code: str, start: date, end: date) -> dict[date, float]:
    params = {"indexCode": code, "startDate": start.strftime("%Y%m%d"),
              "endDate": end.strftime("%Y%m%d")}
    response = fetch_json(_URL, params=params, referer="https://www.csindex.com.cn/")
    if (not isinstance(response, dict) or response.get("success") is not True
            or response.get("code") not in ("200", 200) or not isinstance(response.get("data"), list)):
        raise DataError("中证指数查询失败或响应格式异常")
    closes = {}
    for row in response["data"]:
        if not isinstance(row, dict) or row.get("indexCode") != code:
            raise DataError("中证指数记录与基准代码不符")
        stamp = row.get("tradeDate")
        try:
            if not isinstance(stamp, str) or len(stamp) != 8 or not stamp.isascii() or not stamp.isdigit():
                raise ValueError
            day = datetime.strptime(stamp, "%Y%m%d").date()
        except ValueError:
            raise DataError("中证指数交易日期无效") from None
        if not start <= day <= end or day in closes:
            raise DataError("中证指数交易日期越界或重复")
        close = row.get("close")
        if type(close) not in (int, float) or close <= 0 or (type(close) is float and not isfinite(close)):
            raise DataError("中证指数收盘点位必须为有限正数")
        closes[day] = close
    return closes


def get_benchmark(symbol: str, start: str, end: str, *, sessions: set[date] | None = None) -> dict:
    """Return every closed session in the interval, using an optional verified exchange calendar."""
    from . import _interval

    if not isinstance(symbol, str) or symbol not in BENCHMARKS:
        raise DataError("基准仅支持 " + "、".join(BENCHMARKS))
    first, last = _interval(start, end)
    if first < date(1990, 12, 19):
        raise DataError("基准日期范围无效")
    if sessions is None:
        sessions = trading_days(first, last)
    if not isinstance(sessions, (set, frozenset)) or any(
        type(d) is not date or d.weekday() >= 5 for d in sessions
    ):
        raise DataError("基准交易日历格式无效")
    expected = {day for day in sessions if first <= day <= last}
    if not expected:
        raise DataError("基准区间没有交易日")
    now = datetime.now(SHANGHAI)
    if now.date() in expected and now.time() < time(15, 30):
        raise DataError("当日基准日线尚未完成")

    closes = {}
    # Keep each response bounded and skip non-trading prefixes and suffixes.
    left, final = min(expected), max(expected)
    while left <= final:
        right = min(left + timedelta(days=729), final)
        closes.update(_window(symbol[:6], left, right))
        left = right + timedelta(days=1)
    if closes.keys() != expected:
        raise DataError(f"基准与交易日历不符，缺少 {len(expected - closes.keys())} 日，"
                        f"多出 {len(closes.keys() - expected)} 日")
    return {
        "kind": "benchmark", "symbol": symbol, "source": "csindex", "currency": "CNY",
        "timezone": SHANGHAI.key,
        "data": [{"date": day.isoformat(), "close": closes[day]} for day in sorted(closes)],
    }
