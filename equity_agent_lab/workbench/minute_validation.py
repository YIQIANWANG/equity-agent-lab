"""Compare immutable intraday versions on a single synchronized, in-memory window."""
from datetime import date, datetime, time
from typing import Literal, Optional

from pydantic import Field

from .. import market
from ..backtest import intraday
from ..backtest.data import fingerprint
from ..market.minutes import bar_ends
from . import minute_feed, minute_strategies, watch
from .theses import Day


class Comparison(watch.Input):
    source: Literal["sample", "online"]
    symbol: Optional[str] = Field(default=None, min_length=1, max_length=16)
    group: Optional[watch.Group] = None
    strategies: list[watch.Key] = Field(min_length=1, max_length=8)
    cash: float = Field(gt=0, le=10**12, allow_inf_nan=False)
    start: Optional[Day] = None
    end: Optional[Day] = None


def _sessions(body, now):
    if body.source == "sample":
        if body.start is not None or body.end is not None:
            raise ValueError("合成样本使用固定日期，不能传入在线区间")
        return {date(2025, 1, d) for d in (6, 7, 8)}
    if not body.start or not body.end:
        raise ValueError("在线比较需要起止日期")
    first, last = date.fromisoformat(body.start), date.fromisoformat(body.end)
    if first.year < 1991 or not 0 <= (last - first).days <= 366:
        raise ValueError("请核对起止日期，在线比较限近期数据")
    if last > now.date():
        raise ValueError("结束日期不得晚于今天")
    days = market.trading_days(first, last)
    if not days:
        raise ValueError("区间内没有交易日")
    if now.date() in days and now.time() < time(15, 30):
        raise ValueError("仅允许已结束的交易日，当日数据请于上海时间 15:30 后验证")
    return days


def _no_fill(state, orders, spec):
    reasons = []
    if any(pos["count"] < spec["slow"] for pos in state["positions"].values()):
        reasons.append("有效周期不足，慢线尚未预热完成")
    if any(order["status"] == "deferred" for order in orders):
        reasons.append("存在顺延")
    if any(order["status"] == "rejected" for order in orders):
        reasons.append("存在拒单，请核对本金和最小买入量")
    if any(pos["pending"] for pos in state["positions"].values()):
        reasons.append("期末有待执行信号")
    return f"{spec['name']} v{spec['version']} 无成交，" + ("，".join(reasons) or "区间内无买入信号")


def compare(store, body, *, now=None):
    now = (now or datetime.now(market.SHANGHAI)).astimezone(market.SHANGHAI)
    if bool(body.symbol) == bool(body.group):
        raise ValueError("请选择一只股票或一个自选组")
    if len(set(body.strategies)) != len(body.strategies):
        raise ValueError("策略版本不能重复")
    symbols = ([market.parse_symbol(body.symbol).canonical] if body.symbol
               else watch.group_members(store, body.group))
    if len(symbols) > 30:
        raise ValueError("单次比较最多 30 只股票")
    initial = intraday.initial(symbols, body.cash)
    specs = [minute_strategies.strategy(store, key) for key in body.strategies]
    intervals = {s["interval"] for s in specs}
    days = _sessions(body, now)
    if body.source == "sample":
        batches, warnings = minute_feed.sample(symbols, intervals)
    else:
        batches, warnings = minute_feed.load(symbols, days, intervals, now)
    if body.group:
        warnings.append("按当前自选组名单回放，可能包含事后筛选偏差，不能作为独立样本外验证。")
    inputs = {}
    for interval in intervals:
        # Detect whole missing sessions as well as leading or trailing partial days.
        expected = [stamp.isoformat() for day in sorted(days) for stamp in bar_ends(day, interval)]
        if [f["time"] for f in batches.get(interval, [])] != expected:
            raise ValueError(f"{interval} 分钟行情未覆盖完整区间，已停止比较")
        inputs[interval] = fingerprint(batches[interval])
    traces = []
    for spec in specs:
        interval = spec["interval"]
        result = intraday.advance(initial, spec, batches[interval])
        state = result["state"]
        metrics = dict(final_equity=state["equity"], fees=state["fees"], fills=state["fills"],
                       max_drawdown_pct=state["max_drawdown_pct"],
                       return_pct=round((state["equity"] / body.cash - 1) * 100, 8))
        if not state["fills"]:
            warnings.append(_no_fill(state, result["orders"], spec))
        digest = fingerprint(["minute-validation-v1", body.source, symbols, body.cash, spec, inputs[interval]])
        traces.append(dict(strategy=spec, curve=result["curve"], orders=result["orders"],
                           metrics=metrics, digest=digest))
    return dict(symbols=symbols, source=body.source, cash=body.cash, start=min(days).isoformat(),
                end=max(days).isoformat(), warnings=warnings, traces=traces)


def register(app, store):
    @app.post("/api/minute-validation")
    def validate(body: Comparison):
        return compare(store, body)
