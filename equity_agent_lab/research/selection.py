"""Build a dated shortlist without observing subsequent returns or disclosures."""

from decimal import ROUND_HALF_UP, Decimal, localcontext

from ..backtest.data import fingerprint
from .factors import NonPositiveEarnings, calculate_factors
from .inputs import Inputs
from .plan import parse_plan


def _failures(values, filters):
    failed = []
    for name, limits in filters.items():
        value = values[name]
        if ("min" in limits and value < Decimal(str(limits["min"]))) or (
                "max" in limits and value > Decimal(str(limits["max"]))):
            failed.append(name)
    return failed


def _factor_evidence(values, report):
    meta = {"factor_sha256": fingerprint({k: str(v.normalize()) for k, v in values.items()})}
    if report:
        meta.update({key: report[key] for key in ("period", "as_of", "notice_date", "update_date")})
        meta["report_source"] = report["source"]
    return meta


def select(plan, factors, inputs):
    as_of = plan["as_of"]
    ranked, excluded, unavailable = [], [], []
    evidence = {}
    for member in plan["universe"]["members"]:
        code = member["symbol"]
        try:
            _, bars, evidence[code] = inputs.security(code, as_of)
            if bars[-1].blocked:
                excluded.append({"symbol": code, "reason": bars[-1].blocked})
                continue
            if evidence[code]["source"] == "eastmoney" and "dividend_yield_pct" in factors:
                raise ValueError("备用行情未提供分红事件，不能计算股息率")
            report = None
            if "report_period" in plan:
                report = inputs.financials(code, plan["report_period"], as_of)
            values = calculate_factors(bars, plan["lookback"], factors, report)
            evidence[code].update(_factor_evidence(values, report))
        except NonPositiveEarnings as error:
            evidence[code].update(_factor_evidence({"basic_eps": error.eps}, report))
            excluded.append({"symbol": code, "reason": "nonpositive_eps", "failed": ["pe"]})
            continue
        except ValueError as error:
            unavailable.append({"symbol": code, "reason": str(error)})
            continue
        failed = _failures(values, plan["filters"])
        if failed:
            excluded.append({"symbol": code, "reason": "threshold", "failed": failed})
        else:
            ranked.append((code, values))

    # Even excluded members affect selection. Validate before publishing any ranking.
    feeds = {meta[key] for meta in evidence.values() for key in ("source", "report_source") if key in meta}
    if "synthetic" in feeds and len(feeds) > 1:
        raise ValueError("选股行情与财报不能混用合成数据与真实数据")

    # Input order is canonical symbol order. Stable sorts preserve it on exact ties.
    for rule in reversed(plan["rank_by"]):
        ranked.sort(key=lambda pair: pair[1][rule["factor"]], reverse=rule["order"] == "desc")
    ranking = [
        {"rank": i, "symbol": code, "factors": {k: float(round(v, 8)) for k, v in values.items()}}
        for i, (code, values) in enumerate(ranked, 1)
    ]
    selected = [code for code, _ in ranked[:plan["top_n"]]]
    warnings = ["成员范围来自指定历史名单，无法自动证明名单完整或没有幸存者偏差。"]
    if unavailable:
        warnings.append("存在缺证或不可评估的成员，当前排名不完整，禁止据此验证。")
    if "report_period" in plan:
        warnings.append("按披露与更新日期检查财报，无法重建历史更正前的版本。")
    if len(selected) < plan["top_n"]:
        warnings.append("通过条件的证券不足 top_n，未放宽条件或补入候选。")
    if any(meta["source"] == "eastmoney" for meta in evidence.values()):
        warnings.append("东财备用行情没有公司行为标记，请核实跨除息日的表现。")
    return {
        "method": "screen-v1", "as_of": as_of, "plan": plan, "selected": selected,
        "ranking": ranking, "excluded": excluded, "unavailable": unavailable,
        "evidence": evidence, "warnings": warnings,
        "run_sha256": fingerprint(["screen-v1", plan, evidence, unavailable, excluded, selected]),
    }


def screen(config: dict, data=None) -> dict:
    """Screen at the close of as_of. Supplying a data bundle disables network access."""
    plan, factors, _ = parse_plan(config)
    inputs = Inputs(config, plan["as_of"], data)
    with localcontext() as context:
        context.prec = 40
        context.rounding = ROUND_HALF_UP
        return select(plan, factors, inputs)
