"""Chronological holdout with a frozen stock list, strategy and equal initial sleeves."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext

from ..backtest import METHOD, _simulate, parse_strategy
from ..backtest.components import market_gate
from ..backtest.data import fingerprint
from ..market import _day
from ..market.benchmark import BENCHMARKS
from .inputs import Inputs
from .performance import score_performance
from .plan import parse_plan
from .selection import select


def _candidates(configs):
    if not isinstance(configs, (list, tuple)) or not configs:
        raise ValueError("至少需要一份候选策略")
    strategies = [parse_strategy(config) for config in configs]
    if len({(s.name, s.version) for s in strategies}) != len(strategies):
        raise ValueError("候选策略的名称与版本组合必须唯一")
    if len({s.initial_cash for s in strategies}) != 1:
        raise ValueError("候选策略须使用相同的单股初始资金")
    if len({s.costs for s in strategies}) != 1:
        raise ValueError("候选策略须使用相同的费率和滑点")
    return sorted(strategies, key=lambda s: (s.name, s.version))


def _normalized_curve(curves, initial_cash, benchmark):
    # score_performance has already checked that every date and account align.
    initial = initial_cash * len(curves)
    anchor = Decimal(str(benchmark[0]["close"]))
    points = [{"date": benchmark[0]["date"], "nav": 1.0, "benchmark": 1.0}]
    for day, rows in zip(benchmark[1:], zip(*curves.values())):
        equity = sum(Decimal(str(row["equity"])) for row in rows)
        close = Decimal(str(day["close"]))
        # Six decimals in percent correspond to eight in a return ratio.
        points.append({"date": day["date"], "nav": float(1 + round((equity - initial) / initial, 8)),
                       "benchmark": float(1 + round((close - anchor) / anchor, 8))})
    return points


@dataclass
class Prepared:
    """Validated candidates and selection before either phase is evaluated."""
    inputs: Inputs
    members: dict
    candidates: list
    selection: dict
    train_end: str
    end: str
    benchmark: str


@dataclass
class Window:
    """Share identical in-memory observations across scenarios within one phase."""
    histories: list
    benchmark: list
    index_history: list


def evaluate(strategy, window, phase="out_of_sample", traces=None):
    curves = {}
    securities = {}
    orders = []
    benchmark = window.benchmark
    gate = market_gate(strategy, window.index_history)
    for symbol, warmup, bars in window.histories:
        account = _simulate(strategy, symbol, bars, warmup=warmup, market_gate=gate)
        curves[symbol.canonical] = account["equity_curve"]
        securities[symbol.canonical] = {**account["metrics"], "pending": account["pending"]}
        if traces is not None:
            orders.extend({"symbol": symbol.canonical, **order} for order in account["orders"])
    stats, score = score_performance(curves, strategy.initial_cash, benchmark)
    if traces is not None:
        traces.append({
            "phase": phase, "name": strategy.name, "version": strategy.version,
            "curve": _normalized_curve(curves, strategy.initial_cash, benchmark),
            "orders": sorted(orders, key=lambda order: (order["date"], order["symbol"])),
            "metrics": dict(stats["portfolio"]), "excess_return_pp": stats["excess_return_pp"],
        })
    fills = sum(s["fills"] for s in securities.values())
    return {
        "strategy": strategy.to_dict(), "securities": securities, "fills": fills,
        "warnings": [] if fills else ["本段没有成交，收益来自持有现金。"],
        **stats,
    }, score, curves


def _window(prepared, anchor, end, strategies, prior=()):
    inputs, members = prepared.inputs, prepared.members
    index, source, index_digest = inputs.benchmark(prepared.benchmark, anchor, end)
    # Inputs checks the shared anchor. Count it only once in the market filter.
    index_history = prior + index[1:] if prior else index
    histories, evidence = [], {}
    components = any(s.schema_version == 2 for s in strategies)
    for code in prepared.selection["selected"]:
        if members[code].get("delisted_on", "9999-12-31") <= end:
            raise ValueError(f"{code} 评估区间涉及退市，缺少退出结算，不能移除样本后继续")
        try:
            symbol, bars, evidence[code] = inputs.security(code, end)
        except ValueError as error:
            raise ValueError(f"{code} 评估数据不完整，请核实退市和停牌情况。{error}") from None
        if components and (source == "synthetic") != (evidence[code]["source"] == "synthetic"):
            raise ValueError("个股和指数不能混用合成数据与真实数据")
        split = len(bars) - (len(index) - 1)
        if split < 1 or bars[split - 1].day.isoformat() != anchor:
            raise ValueError("样本边界未与基准对齐")
        histories.append((symbol, bars[:split], bars[split:]))
    return {
        "anchor": anchor, "start": index[1]["date"], "end": end, "sessions": len(index) - 1,
        "benchmark_source": source, "benchmark_sha256": index_digest, "inputs": evidence,
    }, Window(histories, index, index_history)


def prepare(config, strategies, train_end, end, benchmark, data, *, reader=Inputs):
    """Stop at the selection close. The calendar alone extends to the test end."""
    plan, factors, members = parse_plan(config)
    candidates = _candidates(strategies)
    if not isinstance(benchmark, str) or benchmark not in BENCHMARKS:
        raise ValueError("不支持的基准指数")
    for candidate in candidates:
        if candidate.market_index and candidate.market_index != benchmark:
            raise ValueError("策略的市场指数必须与组合基准一致")
        for member in plan["universe"]["members"]:
            candidate.check_universe(member["symbol"], plan["as_of"])
    if not _day(plan["as_of"]) < _day(train_end) < _day(end):
        raise ValueError("必须满足选股日 < 样本内截止日 < 样本外结束日")
    inputs = reader(config, end, data)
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
        # Excluded members and their financial reports also affected the shortlist.
        if any(s.schema_version == 2 for s in candidates):
            sources = {meta[k] == "synthetic" for meta in selection["evidence"].values()
                       for k in ("source", "report_source") if k in meta}
            if len(sources) > 1:
                raise ValueError("选股行情与财报不能混用合成数据与真实数据")
        codes = selection["selected"]
        if not codes:
            raise ValueError("没有入选股票，无法开展样本外验证")
    return Prepared(inputs, members, candidates, selection, train_end, end, benchmark)


def holdout(prepared, traces=None):
    """Freeze the winner before fetching its test window. Return the window for paired runs."""
    selection, benchmark = prepared.selection, prepared.benchmark
    with localcontext() as context:
        context.prec = 40
        context.rounding = ROUND_HALF_UP
        train, training = _window(prepared, selection["as_of"], prepared.train_end, prepared.candidates)
        train["results"] = []
        scores = []
        for strategy in prepared.candidates:
            row, score, _ = evaluate(strategy, training, "training", traces)
            train["results"].append(row)
            scores.append(score)
        # Candidates have already been sorted by (name, version) to break exact ties.
        winner = prepared.candidates[min(range(len(scores)), key=scores.__getitem__)]
        train["winner"] = {"name": winner.name, "version": winner.version}
        train["frozen_sha256"] = fingerprint([METHOD, selection["run_sha256"], benchmark, train])
        test, window = _window(prepared, prepared.train_end, prepared.end, [winner], training.index_history)
        if test["benchmark_source"] != train["benchmark_source"]:
            raise ValueError("基准来源发生变化")
        baseline, _, curves = evaluate(winner, window, traces=traces)
        test["results"] = [baseline]
        warnings = [
            "固定名单，等额独立账户，样本外重置资金和持仓，只沿用历史指标窗口。",
            "采用普通日涨跌停和固定费率，未模拟特殊证券状态、排队和冲击容量。",
            "价格指数未计分红。个股仅计已标记的税前现金分红，超额收益包含口径差异。",
            "只评估一次时间留出。反复查看样本外结果后调参将破坏独立性。",
        ]
        result = {
            "method": "holdout-v1", "engine": METHOD, "benchmark": benchmark,
            "selection": selection, "training": train, "out_of_sample": test,
            "warnings": warnings,
            "run_sha256": fingerprint(["holdout-v1", train["frozen_sha256"], test]),
        }
        return result, winner, window, curves


def validate(config: dict, strategies: list[dict], *, train_end: str, end: str,
             benchmark: str = "000300.SH", data=None, traces=None) -> dict:
    """Choose once on training returns. An empty traces list receives both phases on success."""
    if traces is not None and (not isinstance(traces, list) or traces):
        raise ValueError("traces 须传入空列表")
    collected = [] if traces is not None else None
    prepared = prepare(config, strategies, train_end, end, benchmark, data)
    result = holdout(prepared, collected)[0]
    if traces is not None:
        traces.extend(collected)
    return result
