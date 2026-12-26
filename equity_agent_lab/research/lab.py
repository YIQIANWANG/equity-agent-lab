"""Preflight and paired holdout experiments. Only summaries leave this module."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, time
from decimal import ROUND_HALF_UP, Decimal, localcontext

from ..backtest.broker import execute
from ..backtest.data import fingerprint
from ..backtest.strategy import strategy_key
from ..market import SHANGHAI
from .inputs import Inputs
from .validation import evaluate, holdout, prepare


class DriftError(ValueError):
    """Previously approved evidence or inputs no longer match."""


class _LabInputs(Inputs):
    """Keep the selection marks in memory for the lot check, without a second fetch."""

    def __init__(self, plan, end, data):
        super().__init__(plan, end, data)
        self.as_of = plan["as_of"]
        self.marks = {}

    def _history(self, code, end):
        batch = super()._history(code, end)
        if batch.get("source") not in (("synthetic",) if self.bundle is not None else ("tencent", "eastmoney")):
            raise ValueError("行情来源与合成或在线实验不符")
        return batch

    def security(self, code, end):
        symbol, bars, evidence = super().security(code, end)
        if end == self.as_of:
            self.marks[code] = (symbol, bars[-1], sum(not b.blocked for b in bars))
        return symbol, bars, evidence

    def benchmark(self, code, start, end):
        rows, source, digest = super().benchmark(code, start, end)
        if (source == "synthetic") != (self.bundle is not None):
            raise ValueError("基准来源与合成或在线实验不符")
        return rows, source, digest


def preview_id(preview):
    return fingerprint(["lab-v1", preview["config"], preview["selection_sha256"],
                        preview["calendar_sha256"], preview["anchor_sha256"]])


def _stress(strategy, extra):
    value = strategy.costs.slippage_bps + extra
    if value >= 10000:
        raise ValueError("原滑点与额外滑点之和必须小于 10000 bp")
    return replace(strategy, costs=replace(strategy.costs, slippage_bps=value))


def _checks(prepared, extra):
    inputs, selection = prepared.inputs, prepared.selection
    checks = []

    def check(label, detail, warn=False):
        checks.append({"label": label, "detail": detail, "level": "warning" if warn else "ok"})

    count = len(selection["evidence"])
    check("数据粒度", f"已核对 {count} 只股票的未复权日线、交易日历和选股日基准点位。")
    finance = "已核对财报披露和更新日期。" if "report_period" in selection["plan"] else "本次未使用财报因子。"
    check("资料可得日", f"名单在选股日已可得，完整性仍须人工确认。{finance}")
    check("成交时点", "收盘决策，次日开盘尝试成交。日线无法验证盘口排队和冲击容量。")
    for strategy in prepared.candidates:
        stressed = _stress(strategy, extra)
        if strategy.initial_cash * strategy.position_pct / 100 <= strategy.costs.minimum_commission:
            raise ValueError(f"{strategy.name} 的买入预算不足以覆盖最低佣金和股款")
        rule = strategy.entry
        periods = [rule.consecutive_down or 0, rule.rsi_below.period if rule.rsi_below else 0,
                   rule.sma_cross_above.slow if rule.sma_cross_above else 0,
                   (strategy.factors.lookback or 0) if strategy.factors else 0]
        cold = 0
        short = [0, 0]
        for code in selection["selected"]:
            symbol, bar, observations = inputs.marks[code]
            cold += observations <= max(periods)
            for i, spec in enumerate((strategy, stressed)):
                fill = execute(side="buy", day=bar.day, bought_on=None, cash=spec.initial_cash, shares=0,
                               opening=bar.close, upper=None, lower=None, star=symbol.code.startswith("688"),
                               strategy=spec)
                short[i] += fill.status != "filled"
        name = f"{strategy.name} · v{strategy.version}"
        if any(short):
            check(name, f"按选股日收盘价估算，原成本下有 {short[0]} 只、压力下有 {short[1]} 只"
                  "资金不足以买入最低股数。实际按成交日价格、限价和费用重新判断。", True)
        else:
            check(name, "按选股日收盘价估算，两种成本下的买入预算都能覆盖各入选股的最低股数及费用。")
        if cold:
            check("个股预热", f"{name} 有 {cold} 只股票在选股日尚缺入场指标历史，数据足够前不会开仓。", True)
        if strategy.market_index:
            check("指数预热", f"{name} 从选股日起累积 {strategy.market.above_sma} 日均线，预热期间不开仓。", True)
    for warning in selection["warnings"]:
        if not warning.startswith("成员范围"):
            check("选股提示", warning, True)
    return checks


def _prepare(config, data):
    fields = {"source", "strategies", "plan", "benchmark", "train_end", "end", "extra_bps"}
    if not isinstance(config, dict) or set(config) != fields:
        raise ValueError("实验配置字段缺失或多余")
    config = deepcopy(config)
    source, rows, extra = config["source"], config["strategies"], config["extra_bps"]
    if source not in ("sample", "online") or (source == "sample") != (data is not None):
        raise ValueError("合成实验需提供完整样本，在线实验不能混入离线数据")
    if type(extra) is not int or not 1 <= extra <= 500:
        raise ValueError("额外滑点须为 1 至 500 个基点的整数")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 12 or not all(isinstance(r, dict) for r in rows):
        raise ValueError("请指定 1 至 12 个候选版本")
    for row in rows:
        name, version = row.get("name"), row.get("version")
        if (not isinstance(name, str) or type(version) is not int
                or row.get("id") != strategy_key(name, version)):
            raise ValueError("策略编号与名称、版本不一致")
    now = datetime.now(SHANGHAI)
    if config["end"] == now.date().isoformat() and now.time() < time(15, 30):
        raise ValueError("当日行情尚未完整，请选择已收盘的样本外结束日")
    specs = [{k: v for k, v in row.items() if k != "id"} for row in rows]
    prepared = prepare(config["plan"], specs, config["train_end"], config["end"],
                       config["benchmark"], data, reader=_LabInputs)
    inputs, selection = prepared.inputs, prepared.selection
    rows.sort(key=lambda row: (row["name"], row["version"]))
    config["strategies"] = [dict(s.to_dict(), id=row["id"]) for s, row in zip(prepared.candidates, rows)]
    # Retain the complete membership intervals and suspension declarations for execution.
    config["plan"]["filters"] = selection["plan"]["filters"]
    for item in selection["evidence"].values():
        if "report_source" in item and (item["report_source"] == "synthetic") != (source == "sample"):
            raise ValueError("财报与选股行情不能混用合成和真实来源")
    as_of = selection["as_of"]
    _, _, anchor = inputs.benchmark(config["benchmark"], as_of, as_of)
    start = inputs.dates.index(as_of) + 1
    split = inputs.dates.index(config["train_end"]) + 1
    preview = {"config": config, "checks": _checks(prepared, extra), "selected": selection["selected"],
               "train_start": inputs.dates[start], "test_start": inputs.dates[split],
               "train_sessions": split - start, "test_sessions": len(inputs.dates) - split,
               "selection_sha256": selection["run_sha256"], "anchor_sha256": anchor,
               "calendar_sha256": fingerprint(inputs.dates)}
    return dict(preview, id=preview_id(preview)), prepared


def preflight(config, *, data=None):
    """Validate daily inputs up to the selection close, without running either phase."""
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 40, ROUND_HALF_UP
        return _prepare(config, data)[0]


def _row(result, extra=0):
    spec, metrics = result["strategy"], result["portfolio"]
    securities = result["securities"].values()

    def total(field):
        return sum(Decimal(str(s.get(field, 0))) for s in securities)

    return {"name": spec["name"], "version": spec["version"], "extra_bps": extra,
            "return_pct": metrics["return_pct"], "max_drawdown_pct": metrics["max_drawdown_pct"],
            "benchmark_pct": result["benchmark"]["return_pct"], "excess_return_pp": result["excess_return_pp"],
            "fills": result["fills"], "fees": float(total("total_fees")), "slippage": float(total("total_slippage")),
            "rejections": int(total("rejections")), "cancellations": int(total("cancellations")),
            "deferred_sessions": int(total("deferred_sessions")), "pending": sum(bool(s["pending"]) for s in securities)}


def _regimes(window, curves, initial_cash):
    # The two training closes immediately before the first test session supply
    # the first classification. Neither today's return nor future data choose a bucket.
    sample = window.index_history[-(len(window.benchmark) + 1):]
    levels = [Decimal(str(r["close"])) for r in sample]
    prior = initial_cash * len(curves)
    buckets = {kind: [] for kind in ("up", "flat", "down")}
    for i, rows in enumerate(zip(*curves.values()), 2):
        move = levels[i - 1] - levels[i - 2]
        boundary = levels[i - 2] * Decimal("0.005")
        kind = "up" if move > boundary else "down" if move < -boundary else "flat"
        equity = sum(Decimal(str(row["equity"])) for row in rows)
        buckets[kind].append((equity / prior, levels[i] / levels[i - 1]))
        prior = equity

    result = []
    for kind, days in buckets.items():
        portfolio = benchmark = Decimal(1)
        for growth, reference in days:
            portfolio *= growth
            benchmark *= reference
        result.append({"kind": kind, "days": len(days),
                       "return_pct": float(round((portfolio - 1) * 100, 6)) if days else None,
                       "benchmark_pct": float(round((benchmark - 1) * 100, 6)) if days else None,
                       "excess_return_pp": float(round((portfolio - benchmark) * 100, 6)) if days else None})
    return result


def run(preview, *, data=None):
    """Recheck the approved snapshot. Never select a second winner at stressed costs."""
    if preview_id(preview) != preview["id"]:
        raise DriftError("锁定实验的参数或指纹发生变化")
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 40, ROUND_HALF_UP
        current, prepared = _prepare(preview["config"], data)
        if current != preview:
            raise DriftError("选股依据、指数锚点或日历已变化，请重新预检并锁定")
        baseline, winner, window, curves = holdout(prepared)
        extra = current["config"]["extra_bps"]
        stressed = evaluate(_stress(winner, extra), window)[0]
        train = baseline["training"]
        scenarios = [_row(baseline["out_of_sample"]["results"][0]), _row(stressed, extra)]
        warnings = list(baseline["warnings"])
        if not scenarios[0]["fills"]:
            warnings.append("原成本样本外没有成交，请结合拒单、顺延和待执行信号核对。")
        return {"winner": train["winner"], "training": [_row(row) for row in train["results"]],
                "scenarios": scenarios, "regimes": _regimes(window, curves, winner.initial_cash),
                "frozen_sha256": train["frozen_sha256"], "run_sha256": baseline["run_sha256"], "warnings": warnings}
