"""Compare unadjusted price moves from the first observable close to a thesis due date."""
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, localcontext

from .. import market
from ..backtest.data import fingerprint, prepare_history
from .inputs import _check_daily
from .performance import _positive, _rounded

_BENCHMARK = "000300.SH"


def _sessions(started, due, now):
    if type(due) is not date or any(not isinstance(t, datetime) or t.utcoffset() is None
                                    for t in (started, now)):
        raise ValueError("论点与查询时间须带时区，复核日须为日期")
    started, now = (t.astimezone(market.SHANGHAI) for t in (started, now))
    if started > now or due > now.date() or (due == now.date() and now.time() < time(15, 30)):
        raise ValueError("请在复核日上海时间 15:30 之后对照收盘表现")
    # A decision at the close cannot take credit for that close, even during publication lag.
    first = started.date() + timedelta(days=int(started.time() >= time(15)))
    if first >= due:
        raise ValueError("保存论点后至复核日至少需要两个收盘日")
    days = _fetch(market.trading_days, first, due)
    if not isinstance(days, (set, frozenset)) or any(
            type(day) is not date or day.weekday() >= 5 or not first <= day <= due for day in days):
        raise ValueError("复盘交易日历无效")
    if len(days) < 2:
        raise ValueError("复盘区间不足两个交易日")
    return days


def _fetch(reader, *args, **kwargs):
    try:
        return reader(*args, **kwargs)
    except (ValueError, TypeError, OSError, RuntimeError, ArithmeticError, LookupError):
        raise ValueError("交易日历、个股或基准数据暂不可用，请核对来源后重试") from None


def _prices(code, days, dates):
    start, end = dates[0], dates[-1]
    stock = _fetch(market.get_history, code, start, end, sessions=days)
    index = _fetch(market.get_benchmark, _BENCHMARK, start, end, sessions=days)
    for series in (stock, index):
        if (not isinstance(series, dict) or series.get("truncated") or series.get("warnings")
                or series.get("missing_dates", []) != []):
            raise ValueError("个股或基准缺行、截断或存在数据源警告，请核对后再复盘")
        _check_daily(series)
    if (stock.get("symbol") != code or stock.get("source") not in ("tencent", "synthetic")
            or stock.get("adjustment_evidence", "day") != "day"):
        raise ValueError("需要指定证券的未复权日线，备用源无法核实公司行为")
    _, bars, digest = prepare_history(stock, (), minimum_tradable=0)
    if [bar.day.isoformat() for bar in bars] != dates or bars[0].blocked or bars[-1].blocked:
        raise ValueError("个股交易日须与日历一致，首尾均须有成交")
    synthetic = stock["source"] == "synthetic"
    if (index.get("kind") != "benchmark" or index.get("symbol") != _BENCHMARK
            or index.get("currency") != "CNY" or index.get("timezone") != "Asia/Shanghai"
            or index.get("source") != ("synthetic" if synthetic else "csindex")):
        raise ValueError("请核实沪深300基准的来源、代码、币种和时区，不能混用合成与真实数据")
    rows = index.get("data")
    if (not isinstance(rows, list) or len(rows) != len(dates)
            or any(not isinstance(r, dict) or r.get("date") != d for r, d in zip(rows, dates))):
        raise ValueError("沪深300基准日期与交易日历不完全一致")
    levels = [_positive(row.get("close"), "基准收盘点位") for row in rows]
    inputs = fingerprint([digest, _BENCHMARK, index["source"], [str(n.normalize()) for n in levels]])
    stock_pct = (bars[-1].close - bars[0].close) * 100 / bars[0].close
    benchmark_pct = (levels[-1] - levels[0]) * 100 / levels[0]
    return {"symbol": code, "benchmark": _BENCHMARK, "start": start, "end": end, "sessions": len(days),
            "stock_pct": _rounded(stock_pct), "benchmark_pct": _rounded(benchmark_pct),
            "excess_pp": _rounded(stock_pct - benchmark_pct), "input_sha256": inputs,
            "source": stock["source"], "benchmark_source": index["source"], "synthetic": synthetic,
            "has_dividend": any(bar.dividend for bar in bars[1:])}


def compare(symbol: str, started: datetime, due: date, now: datetime) -> tuple[dict, list[str]]:
    """Return only the price comparison and matching session dates for paper attribution."""
    code = market.parse_symbol(symbol).canonical
    days = _sessions(started, due, now)
    dates = [d.isoformat() for d in sorted(days)]
    with localcontext() as context:
        context.prec = 50
        context.rounding = ROUND_HALF_UP
        return _prices(code, days, dates), dates
