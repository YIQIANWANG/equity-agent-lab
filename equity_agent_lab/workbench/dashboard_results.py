"""Read-only dashboard projections. No strategy seeding, settlement or research runs."""
import re
from collections import Counter
from datetime import datetime
from math import isclose, isfinite

from ..backtest import METHOD, parse_strategy
from ..backtest.strategy import strategy_key
from ..market import SHANGHAI, parse_symbol
from ..market.benchmark import BENCHMARKS
from ..periodic.history import _matches, _open_record, is_synthetic
from ..providers import read_json
from . import lab, pool_links, strategies
from .paper import _CLOSE
from .reports import check_research_text
from .theses import _day, _local


_INVALID = (*pool_links._INVALID, RecursionError)


def _number(value):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError
    return value


def _checked_return(cash, equity, pct):
    # Legacy daily archives bind the strategy and inputs, but not the result metrics.
    expected = (_number(equity) / _number(cash) - 1) * 100
    if cash <= 0 or equity < 0 or not isclose(_number(pct), expected, abs_tol=0.00000051):
        raise ValueError
    return pct


def _version(row):
    check_research_text(row["name"])
    return f'{row["name"]} v{row["version"]}'


def _card(kind, key, updated, label, title, detail, synthetic, pct=None):
    check_research_text(title, detail)
    return dict(kind=kind, id=key, updated=updated.isoformat(timespec="microseconds"), label=label,
                title=title, detail=detail, synthetic=synthetic, return_pct=pct)


def _interval(start, end, at):
    if not _day(start) <= _day(end) <= at.date():
        raise ValueError
    return f"{start} 至 {end}"


def _check_selection(selection, synthetic):
    if selection["plan"]["as_of"] != selection["as_of"]:
        raise ValueError
    for item in selection["evidence"].values():
        if (item["source"] not in pool_links._FEEDS
                or (item["source"] == "synthetic") != synthetic
                or ("report_source" in item and (item["report_source"] == "synthetic") != synthetic)):
            raise ValueError


def _record(row, key, saved, at):
    method, synthetic = row["method"], is_synthetic(row)
    pct = None
    if method == METHOD:
        symbol = parse_symbol(row["symbol"]).canonical
        if (row["symbol"] != symbol or row["source"] not in pool_links._FEEDS or row["start"] >= row["end"]
                or row["currency"] != "CNY" or not re.fullmatch("[0-9a-f]{64}", row["input_sha256"])):
            raise ValueError
        spec = parse_strategy(row["strategy"])
        spec.check_universe(symbol, row["start"])
        label, title = "单股回测", f'{symbol} · {_version(row["strategy"])}'
        detail = _interval(row["start"], row["end"], at)
        pct = _checked_return(float(spec.initial_cash), row["metrics"]["final_equity"], row["metrics"]["return_pct"])
    elif method == "holdout-v1":
        selection = row["selection"]
        _check_selection(selection, synthetic)
        train, test = row["training"], row["out_of_sample"]
        tested, = test["results"]
        strategy = tested["strategy"]
        if (row["engine"] != METHOD or train["winner"] != {k: strategy[k] for k in ("name", "version")}
                or not any(r["strategy"] == strategy for r in train["results"])
                or selection["unavailable"] or train["anchor"] != selection["as_of"]
                or test["anchor"] != train["end"]):
            raise ValueError
        for phase in (train, test):
            if (not _day(phase["anchor"]) < _day(phase["start"]) <= _day(phase["end"])
                    or phase["benchmark_source"] != ("synthetic" if synthetic else "csindex")
                    or set(phase["inputs"]) != set(selection["selected"])
                    or any(item["source"] != selection["evidence"][code]["source"]
                           for code, item in phase["inputs"].items())):
                raise ValueError
        parse_strategy(strategy)
        label, title = "样本外验证", _version(strategy)
        detail = _interval(test["start"], test["end"], at) + " · 对照" + BENCHMARKS[row["benchmark"]]
        pct = _number(tested["portfolio"]["return_pct"])
    elif method == "close-summary-v1":
        if not re.fullmatch("[A-Za-z0-9._-]{1,64}", row["symbol"]):
            raise ValueError
        label, title = "区间统计", row["symbol"]
        detail = _interval(row["start"], row["end"], at) + " · 价格变动"
        pct = _number(row["return_pct"])
    elif method == "failure-v1":
        # Task names, stage strings and provider messages may contain local context.
        label, title, detail = "任务失败", "任务未完成", row["day"]
        if _day(detail) > at.date():
            raise ValueError
    else:
        if _day(row["as_of"]) > at.date():
            raise ValueError
        if method == "screen-v1":
            _check_selection(row, synthetic)
            label, title = "因子选股", f'{len(row["selected"])} 只入选'
            detail = f'选股日 {row["as_of"]} · {len(row["unavailable"])} 只缺少资料'
        else:
            label, title = "联合研究", f'{len(row["companies"])} 家公司'
            detail = f'研究日 {row["as_of"]} · 报告期 {_day(row["period"])}'
    return _card("record", key, saved, label, title, detail, synthetic, pct)


def _experiment(view, row):
    key, saved = row["id"], _local(row["updated"])
    detail = lab._detail(row, key)
    config, result = detail["config"], detail["result"]
    candidates = config["strategies"]
    if (config["source"] not in ("sample", "online") or not candidates
            or not _day(config["plan"]["as_of"]) < _day(config["train_end"]) < _day(detail["test_start"])
            or any(spec != strategies._public(view.get("strategies", spec["id"])) for spec in candidates)):
        raise ValueError
    interval = _interval(detail["test_start"], config["end"], view.at)
    info = f'样本外 {interval} · 对照{BENCHMARKS[config["benchmark"]]}'
    sample = config["source"] == "sample"
    if result is None:
        return _card("lab", key, saved, "策略实验 · 已锁定", f"{len(candidates)} 个候选版本", info, sample)
    base, stress = result["scenarios"]
    winner = result["winner"]
    if (list(map(pool_links._identity, result["training"])) != list(map(pool_links._identity, candidates))
            or not any(pool_links._identity(c) == pool_links._identity(winner) for c in candidates)
            or any(pool_links._identity(r) != pool_links._identity(winner) for r in (base, stress))
            or base["extra_bps"] != 0 or stress["extra_bps"] != config["extra_bps"]):
        raise ValueError
    return _card("lab", key, saved, "策略实验 · 样本外", _version(winner),
                 info + " · 原成本", sample, _number(base["return_pct"]))


def _paper(view, row):
    key, saved = row["id"], _local(row["updated"])
    symbol = parse_symbol(row["symbol"]).canonical
    entry = dict(symbol=symbol, strategy=None)
    _, synthetic = pool_links._account(view, entry, key, row, view.at)
    title = f"{symbol} · {_version(row)}"
    if row["as_of"] is None:
        if row["pending"] or row["orders"]:
            raise ValueError
        return _card("paper", key, saved, "前向模拟", title, "未结算", synthetic)
    if (datetime.combine(_day(row["as_of"]), _CLOSE, SHANGHAI) > saved
            or row["equity"] != row["curve"][-1]["equity"]):
        raise ValueError
    pct = _checked_return(row["initial_cash"], row["equity"], row["return_pct"])
    description = f'结算至 {row["as_of"]}'
    pending = row["pending"]
    if pending is not None:
        if (pending["side"] not in ("buy", "sell")
                or not _day(row["start"]) <= _day(pending["signal_date"]) <= _day(row["as_of"])):
            raise ValueError
        description += " · 有待执行信号"
    return _card("paper", key, saved, "前向模拟", title, description, synthetic, pct)


def _strategy(row):
    spec = strategies._public(row)
    check_research_text(spec["name"])
    return {k: spec[k] for k in ("id", "name", "version")}


def collect(view):
    """Read visible, unambiguous local results and project only card fields."""
    warnings, other = [], []
    history = list(view.validated("lab", lambda r: _experiment(view, r)))
    paper = list(view.validated("paper", lambda r: _paper(view, r)))
    versions = list(view.validated("strategies", _strategy))
    try:
        files = list(_matches(view.root / "results"))
    except _INVALID:
        files = []
        warnings.append("无法读取本地成果目录")
    counts = Counter(key for _, _, key in files)
    invalid = 0
    for path, method, key in files:
        try:
            if counts[key] != 1:
                raise ValueError
            saved, row = _open_record(path, method, key)
            if saved <= view.at:
                target = history if method in (METHOD, "holdout-v1") else other
                target.append(_record(row, key, saved, view.at))
        except _INVALID:
            invalid += 1
    if invalid:
        warnings.append(f"{invalid} 条本地成果校验失败，已略过")

    # Empty repositories offer the same two examples as strategy management, without seeding.
    if view.fresh_strategies:
        for name in ("one-down", "three-down"):
            try:
                key = strategy_key(name, 1)
                definition = read_json(strategies._EXAMPLES / (name + ".json"))
                versions.append(_strategy(dict(id=key, rev=1, definition=definition)))
            except _INVALID:
                warnings.append("示例策略不可用")
    latest = {}
    for spec in versions:
        name = spec["name"]
        if name not in latest or spec["version"] > latest[name]["version"]:
            latest[name] = spec
    for rows in (history, paper, other):
        rows.sort(key=lambda r: (r["updated"], r["id"]), reverse=True)
    return dict(history=history, paper=paper, other=other, warnings=warnings,
                strategies=[latest[name] for name in sorted(latest)], version_count=len(versions))
