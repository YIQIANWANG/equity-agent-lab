"""Chronological holdout with a frozen stock list, strategy and equal initial sleeves."""

from decimal import ROUND_HALF_UP, localcontext

from ..backtest import METHOD, _simulate, parse_strategy
from ..backtest.data import fingerprint
from ..market import _day
from ..market.benchmark import BENCHMARKS
from .inputs import Inputs
from .performance import score_performance
from .plan import parse_plan
from .selection import select


def _candidates(configs):
    if not isinstance(configs, (list, tuple)) or not configs:
        raise ValueError("至少需要一份 M2 策略")
    strategies = [parse_strategy(config) for config in configs]
    if len({(s.name, s.version) for s in strategies}) != len(strategies):
        raise ValueError("候选策略的名称与版本组合必须唯一")
    if len({s.initial_cash for s in strategies}) != 1:
        raise ValueError("候选策略须使用相同的单股初始资金")
    if len({s.costs for s in strategies}) != 1:
        raise ValueError("候选策略须使用相同的费率和滑点")
    return sorted(strategies, key=lambda s: (s.name, s.version))


def _evaluate(strategy, histories, benchmark):
    curves = {}
    securities = {}
    for symbol, warmup, window in histories:
        account = _simulate(strategy, symbol, window, warmup=warmup)
        curves[symbol.canonical] = account["equity_curve"]
        securities[symbol.canonical] = {**account["metrics"], "pending": account["pending"]}
    stats, score = score_performance(curves, strategy.initial_cash, benchmark)
    fills = sum(s["fills"] for s in securities.values())
    return {
        "strategy": strategy.to_dict(), "securities": securities, "fills": fills,
        "warnings": [] if fills else ["本段没有成交，收益来自持有现金。"],
        **stats,
    }, score


def _phase(inputs, members, codes, strategies, benchmark, anchor, end):
    index, source, index_digest = inputs.benchmark(benchmark, anchor, end)
    histories, evidence = [], {}
    for code in codes:
        if members[code].get("delisted_on", "9999-12-31") <= end:
            raise ValueError(f"{code} 评估区间涉及退市，缺少退出结算，不能移除样本后继续")
        try:
            symbol, bars, evidence[code] = inputs.security(code, end)
        except ValueError as error:
            raise ValueError(f"{code} 评估数据不完整，请核实退市和停牌情况。{error}") from None
        split = len(bars) - (len(index) - 1)
        if split < 1 or bars[split - 1].day.isoformat() != anchor:
            raise ValueError("样本边界未与基准对齐")
        histories.append((symbol, bars[:split], bars[split:]))
    # Stable ties follow the canonical (name, version) order, independent of CLI ordering.
    results, scores = zip(*(_evaluate(strategy, histories, index) for strategy in strategies))
    best = min(range(len(strategies)), key=scores.__getitem__)
    return {
        "anchor": anchor, "start": index[1]["date"], "end": end, "sessions": len(index) - 1,
        "benchmark_source": source, "benchmark_sha256": index_digest,
        "inputs": evidence, "results": list(results),
    }, strategies[best]


def validate(config: dict, strategies: list[dict], *, train_end: str, end: str,
             benchmark: str = "000300.SH", data=None) -> dict:
    """Select once, choose one candidate on training returns, then test once from cash."""
    plan, factors, members = parse_plan(config)
    candidates = _candidates(strategies)
    if not isinstance(benchmark, str) or benchmark not in BENCHMARKS:
        raise ValueError("不支持的基准指数")
    if not _day(plan["as_of"]) < _day(train_end) < _day(end):
        raise ValueError("必须满足选股日 < 样本内截止日 < 样本外结束日")
    inputs = Inputs(config, end, data)
    if train_end not in inputs.dates:
        raise ValueError("样本内截止日必须为交易日")
    if any(not inputs.start <= d <= end for days in inputs.suspended.values() for d in days):
        raise ValueError("停牌日期超出研究窗口")

    with localcontext() as context:
        context.prec = 40
        context.rounding = ROUND_HALF_UP
        selection = select(plan, factors, inputs)
        if selection["unavailable"]:
            first = selection["unavailable"][0]
            raise ValueError(f"股票池存在不可评估成员，停止验证。{first['symbol']} {first['reason']}")
        codes = selection["selected"]
        if not codes:
            raise ValueError("没有入选股票，无法开展样本外验证")
        train, winner = _phase(inputs, members, codes, candidates, benchmark, plan["as_of"], train_end)
        train["winner"] = {"name": winner.name, "version": winner.version}
        train["frozen_sha256"] = fingerprint([METHOD, selection["run_sha256"], benchmark, train])
        # No holdout bar has participated in the ranking, parameter choice or training P&L.
        test, _ = _phase(inputs, members, codes, [winner], benchmark, train_end, end)
        if test["benchmark_source"] != train["benchmark_source"]:
            raise ValueError("基准来源发生变化")
        warnings = [
            "固定名单，等额独立账户，样本外重置资金和持仓，只沿用历史指标窗口。",
            "采用普通日涨跌停和固定费率，未模拟特殊证券状态、排队和冲击容量。",
            "价格指数未计分红。个股仅计已标记的税前现金分红，超额收益包含口径差异。",
            "只评估一次时间留出。反复查看样本外结果后调参将破坏独立性。",
        ]
        return {
            "method": "holdout-v1", "engine": METHOD, "benchmark": benchmark,
            "selection": selection, "training": train, "out_of_sample": test,
            "warnings": warnings,
            "run_sha256": fingerprint(["holdout-v1", train["frozen_sha256"], test]),
        }
