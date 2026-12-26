"""Bounded, in-memory Tencent intraday windows. Times denote the end of a bar."""
import math
from datetime import date, datetime, time, timedelta

from .common import SHANGHAI, DataError, fetch_json, parse_symbol
from .trading import trading_days

INTERVALS = (1, 5, 15, 30, 60)
_URL = "https://ifzq.gtimg.cn/appstock/app/kline/mkline"
_LIMIT = 640


def bar_ends(day, interval):
    """Regular trading blocks are independent, even for hourly candles."""
    if type(interval) is not int or interval not in INTERVALS:
        raise DataError("周期须为 1、5、15、30 或 60 分钟")
    for opening in (time(9, 30), time(13)):
        start = datetime.combine(day, opening, SHANGHAI)
        for offset in range(interval, 121, interval):
            yield start + timedelta(minutes=offset)


def _read(symbol, interval):
    key = f"m{interval}"
    response = fetch_json(_URL, params={"param": f"{symbol.vendor},{key},,{_LIMIT}"})
    try:
        stock = response["data"][symbol.vendor]
        quote = stock["qt"][symbol.vendor]
        rows = stock[key]
        if (type(response["code"]) is not int or response["code"] != 0
                or not isinstance(quote, list) or quote[2] != symbol.code
                or not isinstance(rows, list) or not 0 < len(rows) <= _LIMIT):
            raise ValueError
    except (IndexError, TypeError, KeyError, ValueError):
        raise DataError("腾讯分钟行情缺少指定代码、周期或有效数据") from None
    return rows


def _parse(row):
    try:
        if not isinstance(row, list) or len(row) < 6 or any(isinstance(x, bool) for x in row[1:6]):
            raise ValueError
        stamp = datetime.strptime(row[0], "%Y%m%d%H%M").replace(tzinfo=SHANGHAI)
        if stamp.strftime("%Y%m%d%H%M") != row[0]:
            raise ValueError
        opening, close, high, low, volume = map(float, row[1:6])
        if not (0 < low <= opening <= high and low <= close <= high
                and math.isfinite(high) and 0 <= volume and math.isfinite(volume)):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise DataError("分钟行情时间、价格或成交量异常") from None
    return stamp, {"time": stamp.isoformat(), "open": opening, "high": high,
                   "low": low, "close": close, "volume_lots": volume}


def get_minutes(symbol: str, start: str, end: str, interval: int, *, now=None, sessions=None):
    """Return only complete candles or stop on any coverage gap. No interpolation."""
    code = parse_symbol(symbol)
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        cutoff = now if now is not None else datetime.now(SHANGHAI)
        if cutoff.utcoffset() is None:
            raise ValueError
        cutoff = cutoff.astimezone(SHANGHAI)
        if (first.isoformat() != start or last.isoformat() != end or not first <= last <= cutoff.date()
                or (last - first).days > 366 or type(interval) is not int or interval not in INTERVALS):
            raise ValueError
    except (TypeError, ValueError, AttributeError, OverflowError):
        raise DataError("请核对分钟行情的时间、日期区间和周期") from None
    days = trading_days(first, last) if sessions is None else sessions
    if (not isinstance(days, (set, frozenset))
            or any(type(d) is not date or d.weekday() >= 5 or not first <= d <= last for d in days)):
        raise DataError("交易日历异常")
    expected = {t for day in days for t in bar_ends(day, interval) if t <= cutoff}
    if not expected:
        raise DataError("尚无完整的交易周期")
    auctions = {t.replace(hour=9, minute=30) for t in expected} if interval == 1 else set()
    if len(expected) + len(auctions) > _LIMIT:
        raise DataError("腾讯分钟行情仅查询近期 640 条，请缩短区间")
    rows = _read(code, interval)
    bars = {}
    previous = None
    for row in rows:
        stamp, point = _parse(row)
        if previous is not None and stamp <= previous:
            raise DataError("分钟行情时间重复或乱序")
        previous = stamp
        if not first <= stamp.date() <= last or stamp > cutoff:
            continue
        if interval == 1 and stamp.time() == time(9, 30) and stamp + timedelta(minutes=1) > cutoff:
            continue
        if stamp not in expected and stamp not in auctions:
            raise DataError("分钟行情时间与交易时段或周期不符")
        bars[stamp] = point
    missing = (expected | auctions) - bars.keys()
    if missing:
        raise DataError(f"分钟行情缺少 {len(missing)} 条，首个缺口 {min(missing):%Y-%m-%d %H:%M}，"
                        "请核对近期 640 条覆盖及停牌情况")
    # The m1 source publishes 09:30 auction volume separately. Never trade on a 241st bar.
    for stamp in auctions:
        opening = bars.pop(stamp)
        point = bars[stamp + timedelta(minutes=1)]
        point.update(open=opening["open"], low=min(point["low"], opening["low"]),
                     high=max(point["high"], opening["high"]),
                     volume_lots=opening["volume_lots"] + point["volume_lots"])
        if not math.isfinite(point["volume_lots"]):
            raise DataError("合并开盘成交量异常")
    return {"kind": "minutes", "symbol": code.canonical, "source": "tencent", "interval": interval,
            "timezone": SHANGHAI.key, "currency": "CNY", "adjustment": "none", "start": start, "end": end,
            "fetched_at": datetime.now(SHANGHAI).isoformat(timespec="seconds"),
            "data": list(bars.values()), "missing_dates": [], "truncated": False,
            "warnings": [("腾讯近期分钟单源，无显式复权标记，按成交价处理。"
                          "分钟高低价和成交量汇总可能与日线不一致，不含公司行为信息。")]}
