"""Differences between two saved research summaries, without order or evidence payloads."""

import re
from datetime import date
from decimal import Decimal, localcontext
from math import isfinite


def _pair(before, after):
    return {"before": before, "after": after}


def _change(before, after, unit):
    for value in (before, after):
        if value is not None and (type(value) not in (int, float) or not isfinite(value)):
            raise ValueError("待比较指标须为有限数字或空值")
    delta = None
    if before is not None and after is not None:
        # Compute differences on the decimal representation in the saved JSON.
        delta = float(Decimal(str(after)) - Decimal(str(before)))
        if not isfinite(delta):
            raise ValueError("指标差值超出范围")
    return {**_pair(before, after), "delta": delta, "unit": unit}


def _metrics(a, b, fields):
    return {k: _change(a.get(k), b.get(k), unit) for k, unit in fields.items()
            if k in a or k in b}


def _dates(result):
    method = result["method"]
    if method == "holdout-v1":
        return {"as_of": result["selection"]["as_of"], "train_end": result["training"]["end"],
                "start": result["out_of_sample"]["start"], "end": result["out_of_sample"]["end"]}
    if method == "screen-v1":
        return {k: result["plan"].get(k) for k in ("history_start", "as_of", "report_period")}
    if method == "joint-review-v1":
        return {"selection_as_of": result["selection"]["as_of"], "as_of": result["as_of"],
                "period": result["period"], "comparison_period": result["comparison_period"]}
    return {"start": result["start"], "end": result["end"]}


def _single(a, b, warnings):
    if (a["symbol"], a["currency"]) != (b["symbol"], b["currency"]):
        raise ValueError("单标的结果的证券代码和币种必须一致")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", a["symbol"]) or not re.fullmatch(r"[A-Z]{3}", a["currency"]):
        raise ValueError("证券代码或币种格式无效")
    if a["source"] != b["source"]:
        if "synthetic" in (a["source"], b["source"]):
            raise ValueError("合成行情与真实行情不可直接比较")
        warnings.append("行情来源不同，需复核数据口径。")
    fields = {"return_pct": "pp", "max_drawdown_pct": "pp"}
    if a["method"] == "close-summary-v1":
        if a["adjustment"] != b["adjustment"]:
            raise ValueError("复权方式不同，不能直接比较价格收益")
        fields["observations"] = "count"
        left, right = a, b
    else:
        if a["strategy"] != b["strategy"]:
            warnings.append("策略、资金或成本配置不同，差异不能单独归因于行情。")
        fields.update(net_profit=a["currency"], total_fees=a["currency"], fills="count",
                      win_rate_pct="pp", rejections="count")
        left, right = a["metrics"], b["metrics"]
    return {"symbol": a["symbol"], "currency": a["currency"],
            "input_changed": a["input_sha256"] != b["input_sha256"],
            "metrics": _metrics(left, right, fields)}


def _membership(old, new):
    return {"added": sorted(new - old), "removed": sorted(old - new)}


def _selection(a, b, warnings):
    old, new = set(a["selected"]), set(b["selected"])
    feeds = {item[key] for result in (a, b) for item in result.get("evidence", {}).values()
             for key in ("source", "report_source") if key in item}
    if "synthetic" in feeds and len(feeds) > 1:
        raise ValueError("选股证据混用合成与真实数据，不能直接比较")
    fields = ("filters", "rank_by", "top_n", "lookback", "universe")
    if any(a["plan"][k] != b["plan"][k] for k in fields):
        warnings.append("股票池或筛选配置不同，名次变化也可能来自比较范围或规则变化。")
    if a.get("unavailable") or b.get("unavailable"):
        warnings.append("存在不可评估成员，排名不完整。")

    def ranks(item):
        if "ranking" in item:
            return {row["symbol"]: row["rank"] for row in item["ranking"]}
        # Joint reviews retain only the selected prefix of the ranking.
        return {symbol: i for i, symbol in enumerate(item["selected"], 1)}

    left, right = ranks(a), ranks(b)
    symbols = old | new | left.keys() | right.keys()
    symbols.update(a.get("evidence", {}), b.get("evidence", {}))
    if any(not re.fullmatch(r"[0-9]{6}\.(SH|SZ)", code) for code in symbols):
        raise ValueError("入选或排名证券代码无效")
    if any(type(i) is not int or i < 1 for rank in (left, right) for i in rank.values()):
        raise ValueError("排名应为正整数")
    diff = _membership(old, new)
    diff["rank_changes"] = {s: _pair(left.get(s), right.get(s)) for s in sorted(left.keys() | right.keys())
                            if left.get(s) != right.get(s)}
    diff["inputs_changed"] = a["run_sha256"] != b["run_sha256"]
    if "evidence" in a and "evidence" in b:
        x, y = a["evidence"], b["evidence"]
        diff["evidence_changed"] = sorted(s for s in x.keys() | y.keys() if x.get(s) != y.get(s))
    return diff


def _holdout(a, b, warnings):
    old, new = a["out_of_sample"], b["out_of_sample"]
    left, right = old["results"][0], new["results"][0]
    if any(not re.fullmatch(r"[0-9]{6}\.(SH|SZ)", r["benchmark"]) for r in (a, b)):
        raise ValueError("基准指数代码无效")
    if a["engine"] != b["engine"] or left["strategy"] != right["strategy"]:
        warnings.append("回测引擎或样本外策略配置不同，不能将变化单独归因于行情。")
    if a["selection"]["selected"] != b["selection"]["selected"]:
        warnings.append("样本外组合入选名单或顺序变化。")
    fields = {"return_pct": "pp", "max_drawdown_pct": "pp", "volatility_pct": "pp", "sharpe": "ratio"}
    metrics = _metrics(left["portfolio"], right["portfolio"], fields)
    if a["benchmark"] != b["benchmark"]:
        warnings.append("基准指数不同，省略超额收益、跟踪误差及信息比率的差值。")
    else:
        if old["benchmark_source"] != new["benchmark_source"]:
            warnings.append("基准数据来源变化。")
        metrics.update(_metrics(left, right, {"excess_return_pp": "pp", "tracking_error_pct": "pp",
                                              "information_ratio": "ratio"}))

    def winner(result):
        record = result["training"]["winner"]
        if not re.fullmatch(r"[\w.-]{1,64}", record["name"]) or type(record["version"]) is not int:
            raise ValueError("胜出策略标识无效")
        return {"name": record["name"], "version": record["version"]}

    return {"winner": _pair(winner(a), winner(b)), "benchmark": _pair(a["benchmark"], b["benchmark"]),
            "training_changed": a["training"]["frozen_sha256"] != b["training"]["frozen_sha256"],
            "out_of_sample": metrics}


def _valuation(a, b, same_period):
    models = _pair(a["model"] if a else None, b["model"] if b else None)
    if any(m not in (None, "dcf", "ddm") for m in models.values()):
        raise ValueError("估值模型无效")
    if not a or not b or not same_period:
        return {"model": models, "comparable": False}
    # As-of may advance while the period, model and its parameters remain fixed.
    old, new = ({k: v for k, v in x["assumptions"].items() if k != "as_of"} for x in (a, b))
    if a["model"] != b["model"] or old != new or old["currency"] != "CNY":
        return {"model": models, "comparable": False}

    def base(result):
        return next((r["value_per_share"] for r in result["scenarios"] if r["scenario"] == "base"), None)

    change = _change(base(a), base(b), "CNY/share")
    return {"model": models, "comparable": change["delta"] is not None, "base": change}


def _issues(old, new):
    # One conflict may replace another. Counts alone hide that change.
    return {**_change(len(old), len(new), "count"),
            "added": len(set(new) - set(old)), "removed": len(set(old) - set(new))}


def _company(a, b, same_period):
    left, right = a["disclosures"], b["disclosures"]
    warnings = []
    if any(c["status"] not in ("review_required", "conflict", "partial") for c in (a, b)):
        raise ValueError("公司研究状态无效")
    if (left["start"], left["end"]) != (right["start"], right["end"]):
        warnings.append("公告检索区间变化，移出索引不代表撤回公告。")
    if left["gaps"] or right["gaps"]:
        warnings.append("公告查询存在缺口，不能据索引差异判断是否新增或撤回。")
    if "source" in left and "source" in right:
        old, new = ({e["id"] for e in d["events"]} for d in (left, right))
        if any(not re.fullmatch(r"[0-9]+", identifier) for identifier in old | new):
            raise ValueError("公告编号无效")
        announcements = _membership(old, new)
    else:
        # An unsuccessful query has no index and must not imply removals.
        announcements = {"added": None, "removed": None}
    valuation = _valuation(a["valuation"], b["valuation"], same_period)
    if not valuation["comparable"]:
        warnings.append("估值缺失或模型、币种、期间、假设不一致，不计算估值差。")
    fields = {k: "pp" for k in ("profit_yoy_pct", "revenue_yoy_pct", "eps_yoy_pct", "roe_change_pp")}
    financials = _metrics(a["financials"]["metrics"], b["financials"]["metrics"], fields) if same_period else {}
    groups = a["industry"], b["industry"]
    comparable = same_period and all(groups[0].get(k) == groups[1].get(k)
                                     for k in ("name", "scope", "peers", "company_type"))
    spreads = {}
    if comparable:
        for key in ("profit_yoy_pct", "revenue_yoy_pct", "roe_change_pp"):
            values = [group.get("comparisons", {}).get(key, {}).get("spread_pp") for group in groups]
            if any(v is not None for v in values):
                spreads[key] = _change(*values, "pp")
    elif any(group.get("comparisons") for group in groups):
        warnings.append("同业范围或报告期发生变化，省略相对同业中位数的差值。")
    return {
        "status": _pair(a["status"], b["status"]), "financials": financials,
        "financial_evidence_changed": a["financials"]["evidence"] != b["financials"]["evidence"],
        "industry_spread_pp": spreads,
        "announcements": announcements,
        "conflicts": _issues(a["conflicts"], b["conflicts"]), "gaps": _issues(a["gaps"], b["gaps"]),
        "valuation": valuation, "warnings": warnings,
    }


def _compare(a, b):
    method = a["method"]
    if method != b["method"]:
        raise ValueError("只能对比相同类型和版本的结果")
    warnings = []
    dates = _pair(_dates(a), _dates(b))
    try:
        if any(value is not None and date.fromisoformat(value).isoformat() != value
               for scope in dates.values() for value in scope.values()):
            raise ValueError
    except ValueError:
        raise ValueError("报告日期无效") from None
    if dates["before"] != dates["after"]:
        warnings.append("研究时点或区间不同，差异包含样本时间变化。")
    result = {"method": method, "direction": "after_minus_before", "dates": dates, "warnings": warnings}
    if method in ("close-summary-v1", "daily-long-v1"):
        result.update(_single(a, b, warnings))
    elif method == "screen-v1":
        result["selection"] = _selection(a, b, warnings)
    elif method == "holdout-v1":
        result["selection"] = _selection(a["selection"], b["selection"], warnings)
        result.update(_holdout(a, b, warnings))
    elif method == "joint-review-v1":
        if a["synthetic"] != b["synthetic"]:
            raise ValueError("合成研究与真实研究不可直接比较")
        result["selection"] = _selection(a["selection"], b["selection"], warnings)
        same_period = all(a[k] == b[k] for k in ("period", "comparison_period"))
        if not same_period:
            warnings.append("财务期间不同，省略财务同比指标的差值。")
        left, right = ({c["symbol"]: c for c in x["companies"]} for x in (a, b))
        if left.keys() != set(a["selection"]["selected"]) or right.keys() != set(b["selection"]["selected"]):
            raise ValueError("公司研究记录与入选名单不符")
        result["companies"] = {s: _company(left[s], right[s], same_period)
                               for s in sorted(left.keys() & right.keys())}
    else:
        raise ValueError("不支持的研究结果类型")
    return result


def compare_results(before: dict, after: dict) -> dict:
    """Report only whitelisted summary fields. A delta is always after minus before."""
    try:
        with localcontext() as context:
            context.prec = 48
            return _compare(before, after)
    except (KeyError, TypeError, AttributeError, IndexError, ArithmeticError):
        raise ValueError("保存结果字段缺失或格式异常") from None
