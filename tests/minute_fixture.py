"""Fixed intraday data used only in offline tests."""
from datetime import date, timedelta
from math import sin

from equity_agent_lab import market
from equity_agent_lab.market.minutes import bar_ends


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
                bars[symbol] = {"open": rows[0]["open"], "close": rows[-1]["close"],
                                "high": max(r["high"] for r in rows), "low": min(r["low"] for r in rows),
                                "volume_lots": sum(r["volume_lots"] for r in rows),
                                "limit_up": rows[0]["limit_up"], "limit_down": rows[0]["limit_down"]}
            output.append({"time": end.isoformat(), "bars": bars})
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
                bars[symbol] = {"open": a, "close": b, "high": max(a, b), "low": min(a, b), "volume_lots": 1000,
                                "limit_up": None, "limit_down": None}
            frames.append({"time": stamp.isoformat(), "bars": bars})
    return ({i: aggregate(frames, i) for i in set(intervals)},
            ["合成样本只演示流程，代码仅用于区分样本，不代表个股实际走势。"])
