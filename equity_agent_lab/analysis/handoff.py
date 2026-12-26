"""Verify the dated shortlist only. Performance and raw factor values are not inputs."""

import re

from ..backtest.data import fingerprint
from ..market import DataError, _day
from ..research.plan import parse_plan


def _exclusions(rows, plan, factors):
    reasons = {}
    if not isinstance(rows, list):
        raise DataError("缺少落选记录")
    for row in rows:
        code, reason = row["symbol"], row["reason"]
        if not isinstance(code, str) or code in reasons:
            raise ValueError("落选名单证券代码无效或重复")
        fields = {"symbol", "reason"}
        if reason == "threshold":
            fields.add("failed")
            failed = row["failed"]
            if (not isinstance(failed, list) or not failed or failed != sorted(set(failed))
                    or not set(failed) <= plan["filters"].keys()):
                raise ValueError("未通过的因子与筛选条件不符")
        elif reason == "nonpositive_eps":
            fields.add("failed")
            if "pe" not in factors or row["failed"] != ["pe"]:
                raise ValueError("非正每股收益的落选记录不符")
        elif reason not in ("suspended", "no_volume"):
            raise ValueError("无法识别落选原因")
        if set(row) != fields:
            raise ValueError("落选记录字段不符")
        reasons[code] = reason
    if list(reasons) != sorted(reasons):
        raise ValueError("落选名单顺序异常")
    return reasons


def _check_evidence(meta, plan, factors, reason):
    source = meta["source"]
    if not isinstance(source, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", source):
        raise ValueError("选股行情来源标识无效")
    as_of = plan["as_of"]
    days = meta["suspended_dates"]
    if (not isinstance(days, list) or days != sorted(set(days))
            or any(_day(d).weekday() >= 5 or not plan["history_start"] <= d <= as_of for d in days)
            or (as_of in days) != (reason == "suspended")):
        raise ValueError("选股停牌记录与日期或名单不符")

    blocked = reason in ("suspended", "no_volume")
    hashes = ["history_sha256"] if blocked else ["history_sha256", "factor_sha256"]
    if any(not re.fullmatch(r"[0-9a-f]{64}", meta[key]) for key in hashes):
        raise ValueError("选股输入指纹格式错误")
    expected = {"source", "suspended_dates", *hashes}
    if not blocked and "dividend_yield_pct" in factors and source == "eastmoney":
        raise ValueError("备用行情不支持股息率筛选")
    if not blocked and "report_period" in plan:
        expected.update({"period", "notice_date", "update_date", "as_of", "report_source"})
        if (meta["report_source"] not in ("eastmoney", "synthetic")
                or meta["period"] != plan["report_period"] or _day(meta["as_of"]) > _day(as_of)):
            raise ValueError("选股财报来源、报告期或资料截止日不符")
        for key in ("notice_date", "update_date"):
            day = _day(meta[key])
            if not _day(meta["period"]) <= day <= _day(meta["as_of"]) or day >= _day(as_of):
                raise ValueError("选股财报披露或更新时点不符")
    if set(meta) != expected:
        raise ValueError("选股证据字段不符")


def _read(selection):
    if not isinstance(selection, dict) or selection.get("method") != "screen-v1":
        raise ValueError("需要 screen-v1 选股结果或 holdout-v1 中的选股记录")
    if selection["unavailable"] != []:
        raise ValueError("股票池存在不可评估成员，无法使用不完整的选股结果")
    selected = selection["selected"]
    if not isinstance(selected, list) or not selected:
        raise ValueError("选股结果中没有入选股票")
    plan, factors, _ = parse_plan(selection["plan"])
    # Dict equality conflates integers and floats, while M3 hashes canonical JSON numbers.
    if (fingerprint(plan) != fingerprint(selection["plan"]) or plan["as_of"] != selection["as_of"]
            or _day(plan["as_of"]).weekday() >= 5):
        raise ValueError("选股计划未规范化或选股日期不符")
    evidence, excluded = selection["evidence"], selection["excluded"]
    digest = fingerprint(["screen-v1", plan, evidence, [], excluded, selected])
    if digest != selection["run_sha256"]:
        raise ValueError("选股指纹不匹配，请重新运行选股")

    # M3 omits ranking and warnings from the hash. Check coverage and the selected prefix.
    members = {m["symbol"] for m in plan["universe"]["members"]}
    if not isinstance(evidence, dict) or set(evidence) != members:
        raise ValueError("证据未覆盖选股日股票池")
    reasons = _exclusions(excluded, plan, factors)
    ranking = selection["ranking"]
    if not isinstance(ranking, list):
        raise DataError("缺少完整排名")
    ranked = []
    for i, row in enumerate(ranking, 1):
        if type(row["rank"]) is not int or row["rank"] != i or row["symbol"] not in members:
            raise ValueError("排名序号或证券代码不符")
        ranked.append(row["symbol"])
    if (len(ranked) + len(reasons) != len(members) or (set(ranked) | reasons.keys()) != members
            or ranked[:plan["top_n"]] != selected):
        raise ValueError("排名、落选与入选名单不一致")
    for code, meta in evidence.items():
        _check_evidence(meta, plan, factors, reasons.get(code))

    warnings = ["选股指纹用于检查记录一致性，历史股票池完整性和幸存者偏差仍需核实。"]
    if "report_period" in plan:
        warnings.append("选股财报按日期检查，无法还原更正前的版本。")
    if len(selected) < plan["top_n"]:
        warnings.append("符合条件的证券不足 top_n，沿用实际入选名单。")
    if any(meta["source"] == "eastmoney" for meta in evidence.values()):
        warnings.append("备用行情缺少公司行为标记，请核实跨除息日的表现。")
    feeds = {m[key] for m in evidence.values() for key in ("source", "report_source") if key in m}
    if "synthetic" in feeds and len(feeds) > 1:
        raise ValueError("不能在同一次选股中混用合成数据与其他来源")
    if "synthetic" in feeds:
        warnings.append("选股证据包含合成数据，仅用于流程验证。")
    return {"as_of": plan["as_of"], "selected": list(selected), "plan": plan,
            "run_sha256": digest, "warnings": warnings,
            "sources": {code: evidence[code]["source"] for code in selected}}


def read_selection(result: dict) -> dict:
    """Accept live or saved M3 results. Never use training or holdout results."""
    if not isinstance(result, dict):
        raise DataError("选股输入必须为 JSON 对象")
    selection = result.get("selection") if result.get("method") == "holdout-v1" else result
    try:
        return _read(selection)
    except (KeyError, TypeError, ArithmeticError, RecursionError, UnicodeError):
        raise ValueError("选股记录缺失或格式错误") from None
