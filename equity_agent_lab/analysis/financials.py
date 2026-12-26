"""Compute matched-period changes and peer comparisons without persisting raw financials."""

from statistics import median

from .. import market
from ..backtest.data import fingerprint
from ..market.disclosures import _METRICS
from ..research.factors import reported_metrics


def _report(data, code, period, plan):
    if data is None:
        raw = market.get_financials(code, period, as_of=plan["through"])
    else:
        reports = data["financials"].get(code)
        raw = reports.get(period) if isinstance(reports, dict) else None
    if (not isinstance(raw, dict) or raw.get("symbol") != code or raw.get("market") != code[-2:]
            or raw.get("period") != period or not isinstance(raw.get("data"), dict)
            or (raw.get("source") == "synthetic") != plan["synthetic"]):
        raise ValueError("财务摘要缺失或证券、期间、来源不匹配")
    names = {key for key in _METRICS if isinstance(raw["data"].get(key), dict)
             and raw["data"][key].get("value") is not None}
    values = reported_metrics(raw, plan["as_of"], names)
    evidence = {key: raw[key] for key in
                ("symbol", "source", "report", "period", "notice_date", "update_date", "as_of")}
    evidence["fields"] = {k: _METRICS[k][0] for k in sorted(values)}
    evidence["input_sha256"] = fingerprint({k: str(v.normalize()) for k, v in values.items()})
    return values, evidence


def _cross_check(code, period, values, meta, checks):
    conflicts = []
    for name, value in list(values.items()):
        check = checks.get((code, period, name))
        if not check:
            continue
        other, source = check
        # A zero primary value has no defined relative error.
        deviation = abs(other - value) * 100 / abs(value) if value else None
        conflict = deviation > 1 if value else other != 0
        meta.setdefault("checks", {})[name] = {
            "source": source, "unit": _METRICS[name][2],
            "difference_pct": float(round(deviation, 6)) if deviation is not None else None,
            "status": "conflict" if conflict else "within_tolerance",
            "input_sha256": fingerprint(str(other.normalize())),
        }
        if conflict:
            conflicts.append(f"{code} {period} {_METRICS[name][1]}复核不一致，暂停使用该字段并回查原件。")
            del values[name]
    return conflicts


def financial_review(code, plan, data):
    gaps, conflicts, evidence = [], [], {}
    reports = []
    for period in plan["periods"]:
        try:
            values, meta = _report(data, code, period, plan)
        except ValueError as error:
            gaps.append(f"{code} {period} {error}")
            reports.append({})
            continue
        evidence[period] = meta
        missing = [_METRICS[k][1] for k in _METRICS if k not in values]
        if missing:
            gaps.append(f"{code} {period} 缺少{'、'.join(missing)}。")
        conflicts.extend(_cross_check(code, period, values, meta, plan["checks"]))
        reports.append(values)

    current, previous = reports
    metrics = {}
    counters = []
    for key, metric in (("revenue", "revenue_yoy_pct"), ("net_profit_parent", "profit_yoy_pct"),
                        ("basic_eps", "eps_yoy_pct")):
        if key not in current or key not in previous:
            continue
        if previous[key] > 0:
            metrics[metric] = (current[key] / previous[key] - 1) * 100
        else:
            gaps.append(f"{_METRICS[key][1]}上年同期非正，不计算通常的同比增速。")
            if key == "net_profit_parent":
                counters.append("上年同期归母净利润非正，需区分低基数、扭亏和持续盈利。")
    if "weighted_roe_pct" in current and "weighted_roe_pct" in previous:
        metrics["roe_change_pp"] = current["weighted_roe_pct"] - previous["weighted_roe_pct"]

    revenue, profit = metrics.get("revenue_yoy_pct"), metrics.get("profit_yoy_pct")
    if profit is None or revenue is None:
        assessment = "无法同时核实营业收入和归母净利润的同比表现。"
    elif profit < revenue:
        assessment = "归母净利润同比增速低于营业收入增速。"
        counters.append("费用、减值或非经常损益都可能影响增速差，需查附注才能归因。")
    elif profit > revenue:
        assessment = "归母净利润同比增速高于营业收入增速。"
        counters.append("一次性收益或上年基数偏低也能造成这一差异，需核对扣非和现金流。")
    else:
        assessment = "归母净利润与营业收入同比增速相同。"
    if metrics.get("roe_change_pp", 0) < 0:
        counters.append("同期加权 ROE 下降，需查权益基数和盈利变化。")
    if profit is not None and profit < 0:
        counters.append("归母净利润同比下降，不能由相对增速优势推断盈利扩张。")
    return {
        "metrics": metrics, "assessment": assessment,
        "evidence": evidence, "counterevidence": counters,
        "invalidation_conditions": ["追溯重述、会计口径或合并范围变化使两期数据不可比。"],
        "gaps": gaps, "conflicts": conflicts,
    }


def industry_review(code, group, reviews, disclosures):
    if not group:
        return {"gaps": ["缺少有日期与范围的同业分组，未做行业比较。"]}
    peers = [s for s in group["members"] if s != code]
    comparisons, gaps, counter = {}, [], []
    own = reviews[code]["metrics"]
    disputed = [s for s in peers if reviews[s]["conflicts"] or disclosures.get(s, {}).get("conflicts")]
    if disputed:
        counter.append(f"{'、'.join(disputed)} 有未解决的披露问题，同业差异须待原件复核。")
    for name in ("revenue_yoy_pct", "profit_yoy_pct", "roe_change_pp"):
        if name not in own or not peers:
            continue
        missing = [s for s in peers if name not in reviews[s]["metrics"]]
        if missing:
            gaps.append(f"{name} 缺少 {'、'.join(missing)} 的可比数据，未缩减样本重算。")
            continue
        midpoint = median([reviews[s]["metrics"][name] for s in peers])
        comparisons[name] = {"median": float(round(midpoint, 6)),
                             "spread_pp": float(round(own[name] - midpoint, 6))}
    if not comparisons:
        gaps.append("缺少可比的同业指标。")
    if len(peers) == 1:
        counter.append("仅一只对照股票，个体差异可能主导比较。")
    if ("profit_yoy_pct" in comparisons and "revenue_yoy_pct" in comparisons
            and comparisons["profit_yoy_pct"]["spread_pp"] * comparisons["revenue_yoy_pct"]["spread_pp"] < 0):
        counter.append("营收与归母净利润增速相对同业中位数的方向相反。")
    return {
        "name": group["name"], "scope": group["scope"], "source": group["source"],
        "company_type": group["company_type"], "peers": peers, "comparisons": comparisons,
        "evidence": [code] + peers, "counterevidence": counter,
        "invalidation_conditions": ["业务结构、统计范围或样本成员改变时须重新核对可比性。"],
        "gaps": gaps,
    }
