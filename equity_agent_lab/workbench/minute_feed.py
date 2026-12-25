"""In-memory multi-stock frame assembly, with a shared exchange calendar."""
from math import sin
from concurrent.futures import ThreadPoolExecutor
from datetime import date, time, timedelta
from decimal import Decimal

from .. import market
from ..backtest.data import price_limits
from ..market.minutes import bar_ends, get_minutes

WARNING = ("按普通交易日估算涨跌停，特殊处理、上市初期和未标注公司行为可能无法识别。"
           "按开盘价与滑点模拟，不含盘口、排队和部分成交。")


def _references(symbol, days, prior, now):
    """Only previous closes enter the engine. Closing prices today are for feed validation."""
    intraday = now.date() in days and now.time() < time(15, 30)
    sessions = days | {prior}
    if intraday:
        sessions = sessions - {now.date()}
    raw = market.get_history(symbol, prior.isoformat(), max(sessions).isoformat(), sessions=sessions)
    rows = {date.fromisoformat(r["date"]): r for r in raw["data"]}
    if (raw["symbol"] != symbol or raw["missing_dates"] or raw["adjustment"] != "none"
            or raw["source"] != "tencent" or set(rows) != sessions or len(rows) != len(raw["data"])):
        raise ValueError(f"{symbol} 缺少腾讯完整不复权日线，不能核对昨收和公司行为")
    if any(rows[d].get("cash_dividend") or rows[d].get("unsupported_action") for d in sessions if d != prior):
        raise ValueError(f"{symbol} 区间含公司行为，暂不支持分钟模拟")
    if intraday:
        snap = market.get_quote(symbol)
        quote = snap["data"]
        if (snap["symbol"] != symbol or snap["freshness"] not in ("recent", "last_session")
                or quote["quote_time"][:10] != now.date().isoformat()
                or "ST" in quote["name"].upper() or quote["prev_close"] != rows[max(sessions)]["close"]):
            raise ValueError(f"{symbol} 盘中昨收无法核对或涉及特殊交易规则")
    previous = prior
    code = market.parse_symbol(symbol)
    limits = {}
    for day in sorted(days):
        up, down = price_limits(code, day, Decimal(str(rows[previous]["close"])))
        limits[day.isoformat()] = dict(limit_up=float(up), limit_down=float(down))
        previous = day
    return limits, rows


def load(symbols, days, intervals, now):
    """Caller provides all expected exchange dates, including the first partial session."""
    now = now.astimezone(market.SHANGHAI)
    if (not symbols or len(symbols) > 30 or len(symbols) != len(set(symbols))
            or not days or not intervals or max(days) > now.date() or (max(days) - min(days)).days > 366):
        raise ValueError("请选择最多 30 只股票和有效的近期交易区间")
    start, end = min(days), max(days)
    before = market.trading_days(start - timedelta(days=25), start - timedelta(days=1))
    if not before:
        raise ValueError("找不到首日前一个交易日")
    batches = {}
    for interval in set(intervals):
        stamps = [t.isoformat() for d in sorted(days) for t in bar_ends(d, interval) if t <= now]
        if not stamps or len(stamps) > 640:
            raise ValueError(f"{interval} 分钟行情只覆盖近期 640 条，请缩短区间或等待收盘")
        batches[interval] = [dict(time=t, bars={}) for t in stamps]

    def read(symbol):
        limits, daily = _references(symbol, days, max(before), now)
        prepared, warnings = {}, []
        for interval, frames in batches.items():
            raw = get_minutes(symbol, start.isoformat(), end.isoformat(), interval, sessions=days, now=now)
            if (raw["symbol"] != symbol or raw["interval"] != interval or raw["adjustment"] != "none"
                    or raw["source"] != "tencent" or raw["missing_dates"] or raw["truncated"]
                    or [r["time"] for r in raw["data"]] != [f["time"] for f in frames]):
                raise ValueError(f"{symbol} 分钟行情与请求或交易日历不一致")
            warnings.extend(raw["warnings"])
            points = []
            for row in raw["data"]:
                stamp = row["time"]
                day = date.fromisoformat(stamp[:10])
                if (day in daily and stamp[11:16] == "15:00"
                        and daily[day]["close"] != row["close"]):
                    raise ValueError(f"{symbol} {day} 日线收盘与分钟收盘不一致")
                point = dict(row, **limits[stamp[:10]])
                if not point["limit_down"] <= point["low"] <= point["high"] <= point["limit_up"]:
                    raise ValueError(f"{symbol} {day} 存在非常规涨跌幅，请核对公司行为")
                point.pop("time")
                points.append(point)
            prepared[interval] = points
        return symbol, prepared, warnings

    notes = [WARNING]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for symbol, result, warnings in pool.map(read, symbols):
            notes.extend(warnings)
            for interval, points in result.items():
                for frame, point in zip(batches[interval], points):
                    frame["bars"][symbol] = point
    return batches, list(dict.fromkeys(notes))


def aggregate(frames, interval):
    """Resample full one-minute sessions, restarting each block after the break."""
    if not frames or len(frames) % 240:
        raise ValueError("聚合需要完整的一分钟交易日")
    output = []
    symbols = frames[0]["bars"].keys()
    for offset in range(0, len(frames), 240):
        chunk = frames[offset:offset + 240]
        day = date.fromisoformat(chunk[0]["time"][:10])
        if (not symbols or (offset and frames[offset - 1]["time"] >= chunk[0]["time"])
                or any(item["bars"].keys() != symbols or item["time"] != stamp.isoformat()
                       for item, stamp in zip(chunk, bar_ends(day, 1)))):
            raise ValueError("分段聚合缺少连续分钟或标的")
        for index, end in enumerate(bar_ends(day, interval)):
            bars = {}
            for symbol in symbols:
                rows = [f["bars"][symbol] for f in chunk[index*interval:(index+1)*interval]]
                bars[symbol] = dict(open=rows[0]["open"], close=rows[-1]["close"],
                                    high=max(r["high"] for r in rows), low=min(r["low"] for r in rows),
                                    volume_lots=sum(r["volume_lots"] for r in rows),
                                    limit_up=rows[0]["limit_up"], limit_down=rows[0]["limit_down"])
            output.append(dict(time=end.isoformat(), bars=bars))
    return output


def sample(symbols, intervals):
    """Fixed offline fixture. The symbol seeds a path independently of group membership."""
    frames = []
    for offset in range(3):
        day = date(2025, 1, 6) + timedelta(days=offset)
        for stamp in bar_ends(day, 1):
            bars = {}
            for symbol in symbols:
                phase = int(market.parse_symbol(symbol).code) % 10
                value = len(frames) / 28 + phase
                a, b = (round(10 + phase + .36 * sin(x), 2) for x in (value, value + 1 / 28))
                bars[symbol] = dict(open=a, close=b, high=max(a, b), low=min(a, b), volume_lots=1000,
                                    limit_up=None, limit_down=None)
            frames.append(dict(time=stamp.isoformat(), bars=bars))
    return ({i: aggregate(frames, i) for i in set(intervals)},
            ["合成样本只演示流程，代码仅用于区分样本，不代表个股实际走势。"])
