"""Run a validated M3 plan for one scheduled close, without loading a job file."""
from __future__ import annotations

from datetime import date, datetime, time

from .. import market, storage
from ..analysis.handoff import read_selection
from ..periodic import runner
from ..periodic.history import has_offline_inputs
from ..research.plan import parse_plan


def check(plan: dict, window_days: int) -> None:
    parse_plan(plan)
    if type(window_days) is not int or window_days < 2:
        raise ValueError("window_days 须为至少 2 的整数")
    if window_days > (datetime.now(market.SHANGHAI).date() - date(1990, 12, 19)).days + 1:
        raise ValueError("选股窗口超出日线支持范围")


def compute(plan: dict, window_days: int, day: date) -> dict | None:
    """Worker thread performs reads only. Cancellation cannot publish a late result."""
    check(plan, window_days)
    now = datetime.now(market.SHANGHAI)
    if type(day) is not date or day > now.date():
        raise ValueError("执行日须为不晚于上海今天的日期")
    if window_days > (day - date(1990, 12, 19)).days + 1:
        raise ValueError("选股窗口超出日线支持范围")
    sessions = market.trading_days(day, day)
    if not isinstance(sessions, (set, frozenset)) or sessions - {day}:
        raise ValueError("执行日交易日历无效")
    if not sessions:
        return None
    if day.weekday() >= 5 or (day == now.date() and now.time() < time(15, 30)):
        raise ValueError("执行日不是已完成收盘的交易日")
    effective = runner.dated_plan(plan, day, window_days)
    result = runner._execute({"schema_version": 1, "command": "screen",
                              "source": "online", "plan": effective})
    if result["unavailable"]:
        raise runner.JobError("screen", "股票池存在缺证成员，停止选股")
    # A complete screen may legitimately have zero matches. M4's handoff
    # requires a nonempty selection, just like the M5 history reader.
    if result["selected"]:
        read_selection(result)
    return storage.research_record(result)


def publish(store, result):
    if result is None:
        return None
    if has_offline_inputs(result):
        raise ValueError("选股数据来源异常，未保存")
    storage.save_research(result, store.root / storage.RESULTS)
    return result["run_sha256"]
