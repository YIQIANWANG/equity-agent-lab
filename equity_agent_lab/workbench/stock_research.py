"""Read-only research. Share bounded summaries with the HTTP and CLI entrypoints."""
from __future__ import annotations

import math
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import partial
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .. import market
from ..backtest import parse_strategy, run_backtest
from ..engines import summarize
from ..market.common import SHANGHAI, DataError, parse_symbol
from ..market.lookup import lookup
from ..providers import CloseSeries
from ..strategy_inputs import online_history
from . import disclosure_research as disclosures
from .store import Store
from .strategies import strategy

Day = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
FIRST_DAY = date(1990, 12, 19)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Lookup(Input):
    name: str = Field(min_length=2, max_length=16)


class Research(Input):
    symbol: str
    scope: Literal["brief", "overview", "quote", "history", "financials", "announcements", "originals", "news", "valuation"]
    start: Day | None = None
    end: Day | None = None
    period: Day | None = None


class Backtest(Input):
    symbol: str
    start: Day
    end: Day
    strategy_id: str = Field(pattern="^[a-f0-9]{64}$")


def _symbol(text):
    if not re.fullmatch(r"[0-9]{6}(?:\.(?:SH|SZ))?", text):
        raise ValueError("请提供六位沪深 A 股代码，可带 .SH 或 .SZ")
    return parse_symbol(text).canonical


def _failure(reason):
    return {"status": "unavailable", "warnings": [reason]}


def _checked(fn):
    try:
        return fn()
    except DataError as exc:
        # Map known provider failures without copying arbitrary upstream text into the chat.
        if "冲突" in str(exc):
            return _failure("来源冲突，已停止合并，暂不据此计算")
        if "快照" in str(exc):
            return _failure("未取得通过时效与价格校验的快照")
        return _failure("上游不可用或数据未通过校验，请稍后复核")
    except (ValueError, ArithmeticError, KeyError, TypeError, IndexError, OSError, AttributeError):
        return _failure("数据缺失或口径校验失败，不能据此作结论")


def _price(value):
    if type(value) not in (int, float, Decimal) or not math.isfinite(value) or value <= 0:
        raise DataError("价格无效")
    return Decimal(str(value))


def _quote(symbol):
    snapshot = market.get_quote(symbol)
    data = snapshot["data"]
    source = snapshot["source"]
    times = snapshot["source_times"]
    if (snapshot["symbol"] != symbol or snapshot["currency"] != "CNY"
            or source not in ("tencent", "sina") or set(times) - {"tencent", "sina"}
            or times[source] != data["quote_time"] or not math.isfinite(data["change_pct"])):
        raise DataError("快照来源或时间不一致")
    warnings = list(snapshot["warnings"])
    if len(times) == 1 and not warnings:
        warnings.append("仅有单一行情来源")
    check = {"matched": "腾讯与新浪快照价格相同，时间以各源为准",
             "different_times": "两源时点及价格不同，采用较新一份",
             "single": "只有一份有效快照，无法交叉核对"}[snapshot["price_check"]]
    return {"status": "partial" if warnings else "ok", "warnings": warnings,
            "name": data["name"] if re.fullmatch(r"[\w*ＡＢ－-]{1,24}", data["name"]) else None,
            "price": float(_price(data["price"])), "change_pct": data["change_pct"],
            "quote_time": data["quote_time"], "source": source, "source_times": times,
            "session": snapshot["session"], "freshness": snapshot["freshness"], "price_check": check,
            "reference_at": snapshot["reference_at"],
            "fetched_at": snapshot["fetched_at"], "age_seconds": snapshot["age_seconds"]}


def _daily(symbol, first, end, strategy=None):
    window = (symbol, first.isoformat(), end.isoformat())
    result = online_history(strategy, *window) if strategy else market.get_history(*window)
    if (result["symbol"] != symbol or result["currency"] != "CNY"
            or result["adjustment"] != "none" or result["source"] not in ("tencent", "eastmoney")):
        raise DataError("日线标的、币种或来源不符")
    return result


def _trend(symbol, first, end, *, include_volume=False):
    if first > end:
        return _failure("所选区间尚无已完成的收盘日线")
    result = _daily(symbol, first, end)
    dates = result["missing_dates"]
    if dates:
        return dict(_failure("日线缺少交易日，不能按停牌或零收益处理"),
                    missing_count=len(dates), missing_dates=dates[:10], source=result["source"])
    points = tuple((row["date"], _price(row["close"])) for row in result["data"])
    if (len(points) < 2 or not first.isoformat() <= points[0][0] <= points[-1][0] <= end.isoformat()
            or any(a[0] >= b[0] for a, b in zip(points, points[1:]))):
        return _failure("有效日线不足两日或日期顺序异常")
    series = CloseSeries(symbol, result["source"], "CNY", "none", points)
    stats = asdict(summarize(series))
    means = {f"ma{n}": float(round(sum(v for _, v in points[-n:]) / n, 4))
             if len(points) >= n else None for n in (5, 20, 60)}
    warnings = list(result.get("warnings", []))
    if any(r.get("cash_dividend") or r.get("unsupported_action") for r in result["data"]):
        warnings.append("区间存在除权息，价格变化可能受影响")
    if include_volume:
        volumes = [row.get("volume_lots") for row in result["data"][-6:]]
        if not all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in volumes):
            warnings.append("成交量缺失或异常，无法计算量价指标")
        else:
            stats["volume_lots"] = volumes[-1]
            if len(volumes) == 6 and sum(volumes[:-1]) > 0:
                stats["volume_ratio"] = round(volumes[-1] / (sum(volumes[:-1]) / 5), 4)
    return dict(stats, **means, last_close=float(points[-1][1]),
                basis="未复权收盘价，均线按交易日，回撤为收盘峰谷，非含息收益或策略回测",
                status="partial" if warnings else "ok", warnings=warnings)


def _valuation(quote, financials):
    eps = financials.get("annual_eps")
    period = financials.get("annual_period")
    if not quote.get("price") or not period or eps is None or eps <= 0:
        return _failure("缺少有效现价或已披露完整年度正 EPS，静态市盈率不适用")
    annual = next((r for r in financials["annuals"] if r["period"] == period), None)
    day = quote["quote_time"][:10]
    if (not period.endswith("-12-31") or period >= day or not annual or annual["basic_eps"] != eps
            or max(annual["notice_date"], annual["update_date"]) > day):
        return _failure("年度与价格时点不匹配")
    warnings = ["年度口径受分红送转及股本变化影响，不能据此直接给出目标价或买卖结论"]
    if day in (annual["notice_date"], annual["update_date"]):
        warnings.append("价格与年报披露或更新在同一天，日内先后未核实")
    if int(day[:4]) - int(period[:4]) > 1:
        warnings.append("当年上一年度年报未核实，采用更早年度 EPS")
    complete = len(warnings) == 1 and quote["status"] == financials["status"] == "ok"
    multiple = _price(quote["price"]) / _price(eps)
    return {"status": "ok" if complete else "partial",
            "annual_period": period, "basic_eps": eps, "price": quote["price"], "quote_time": quote["quote_time"],
            "static_pe": float(round(multiple, 4)), "basis": "最新快照价 / 已披露年报基本每股收益，非滚动市盈率",
            "warnings": warnings}


def _window(start, end, limit):
    if start < FIRST_DAY:
        raise ValueError("起始日超出可查询范围")
    if start > end or (end - start).days >= limit:
        raise ValueError(f"起止日须有序且不超过 {limit} 个自然日")


def _closed(day, now):
    return day - timedelta(days=int(day == now.date() and now.time() < time(15, 30)))


def _response(symbol, sections):
    states = {row["status"] for row in sections.values()}
    status = "ok" if states == {"ok"} else "unavailable" if states == {"unavailable"} else "partial"
    return {"symbol": symbol, "currency": "CNY", "timezone": "Asia/Shanghai", "status": status,
            "queried_at": datetime.now(SHANGHAI).isoformat(timespec="seconds"), "sections": sections}


def research(body: Research):
    symbol = _symbol(body.symbol)
    scope = body.scope
    now = datetime.now(SHANGHAI)
    end = market._day(body.end) if body.end else now.date()
    if end < FIRST_DAY:
        raise ValueError("截止日期超出可查询范围")
    if body.start and scope not in ("overview", "history", "news", "announcements", "originals"):
        raise ValueError("该查询不接受开始日")
    if body.period and scope != "financials":
        raise ValueError("指定报告期请使用 financials")
    if scope in ("quote", "valuation") and end != now.date():
        raise ValueError("快照和静态估值仅支持当前时点")
    period = market._day(body.period) if body.period else None
    if period and (not FIRST_DAY <= period <= end or
                   (period.month, period.day) not in ((3, 31), (6, 30), (9, 30), (12, 31))):
        raise ValueError("请指定截止日以前的自然季度末")
    if scope == "brief" and body.end:
        raise ValueError("指定历史区间请用 overview")
    overview = scope in ("overview", "brief")
    tasks = {}
    if scope in ("quote", "valuation") or (overview and end == now.date()):
        tasks["quote"] = partial(_quote, symbol)
    if overview or scope == "history":
        first = market._day(body.start) if body.start else max(FIRST_DAY, end - timedelta(days=119))
        _window(first, end, 1830)
        tasks["history"] = partial(_trend, symbol, first, _closed(end, now))
    if overview or scope in ("financials", "valuation"):
        tasks["financials"] = partial(disclosures.financials, symbol, end, period)
    if scope == "originals":
        from . import originals
        first = market._day(body.start) if body.start else max(FIRST_DAY, end - timedelta(days=29))
        _window(first, end, 90)
        tasks["originals"] = partial(originals.check, symbol, first, end)
    if overview or scope in ("announcements", "news"):
        first = (market._day(body.start) if body.start and not overview
                 else max(FIRST_DAY, end - timedelta(days=29)))
        _window(first, end, 90)
        if overview or scope == "announcements":
            tasks["announcements"] = partial(disclosures.announcements, symbol, first, end)
        if overview or scope == "news":
            tasks["news"] = partial(disclosures.news, symbol, first, end)
    with ThreadPoolExecutor(max_workers=4) as pool:
        sections = dict(zip(tasks, pool.map(_checked, tasks.values())))
    if scope == "valuation" or (overview and "quote" in sections):
        sections["valuation"] = _checked(lambda: _valuation(sections["quote"], sections["financials"]))
    if scope == "brief":
        from . import originals
        # Reuse this exact CNINFO index. Do not mix two reads made across a disclosure.
        sections["originals"] = _checked(lambda: originals.check(
            symbol, max(FIRST_DAY, end - timedelta(days=29)), end, index=sections["announcements"]))
        for key in ("announcements", "news"):
            section = sections[key]
            if len(section.get("items", [])) > 3:
                sections[key] = dict(section, items=section["items"][:3], truncated=True, status="partial",
                                     warnings=[*section["warnings"], "简报只列前三条，更多资料须按范围单查。"])
    if overview and end < now.date():
        sections["quote"] = _failure("历史截止日不混入当前快照或现时估值")
    return _response(symbol, sections)


def backtest(root, body: Backtest):
    symbol = _symbol(body.symbol)
    first, end = market._day(body.start), market._day(body.end)
    _window(first, end, 1830)
    if first >= end:
        raise ValueError("回测至少需要两个交易日")
    if _closed(end, datetime.now(SHANGHAI)) < end:
        raise ValueError("当日日线尚未完成，结束日须选最近已收盘日期")
    # Close the database snapshot before fetching data or simulating.
    with Store.read_only(root) as store:
        spec = strategy(store, body.strategy_id, read_only=True)
    spec.pop("id")
    parsed = parse_strategy(spec)

    def simulate():
        history = _daily(symbol, first, end, parsed)
        if history["missing_dates"]:
            return _failure("日线缺行，不能自动作为停牌回测")
        result = run_backtest(parsed, history)
        return {"status": "ok", "strategy_id": body.strategy_id, "name": spec["name"], "version": spec["version"],
                "requested_start": first.isoformat(), "requested_end": end.isoformat(),
                "start": result["start"], "end": result["end"], "metrics": result["metrics"],
                "source": result["source"], "method": result["method"], "run_sha256": result["run_sha256"],
                "pending": result["pending"], "warnings": result["warnings"], "saved": False}
    return _response(symbol, {"backtest": _checked(simulate)})


def candidates(body: Lookup):
    matches = lookup(body.name)
    return {"source": "cninfo", "candidates": matches,
            "note": "核对证券简称及代码，歧义时先确认，空结果不代表未上市"}


def register(app, store):
    app.post("/api/research/lookup")(candidates)
    app.post("/api/research/stock")(research)

    @app.post("/api/research/backtest")
    def simulate(body: Backtest):
        return backtest(store.root, body)
