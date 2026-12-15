"""Join M3 shortlists with dated financial, peer, filing and valuation evidence."""

from decimal import ROUND_HALF_UP, localcontext

from .. import market
from ..backtest.data import fingerprint
from .brief import parse_brief
from .events import analyze_events
from .financials import financial_review, industry_review
from .handoff import read_selection
from .valuation import value_company


__all__ = ["analyze"]


def _events(code, plan, data):
    start, end = plan["event_start"], plan["through"]
    try:
        raw = (market.get_announcements(code, start, end) if data is None
               else data["announcements"].get(code))
        if not isinstance(raw, dict) or (raw.get("source") == "synthetic") != plan["synthetic"]:
            raise ValueError("缺少公告索引或合成数据标记不符")
        return analyze_events(raw, symbol=code, start=start, end=end)
    except ValueError as error:
        return {"start": start, "end": end, "events": [], "gaps": [str(error)], "conflicts": []}


def _valuation(code, plan, review, conflicts):
    if conflicts:
        raise ValueError("存在未解决的财务差异或更正线索，暂缓估值。")
    if plan["periods"][0] not in review["evidence"]:
        raise ValueError("缺少本期财报依据，暂缓估值。")
    if code not in plan["groups"] or code not in plan["valuations"]:
        raise ValueError("缺少企业类型或估值事实和假设，未生成情景。")
    return value_company(plan["valuations"][code], plan["groups"][code]["company_type"],
                         as_of=plan["as_of"].isoformat(), period=plan["periods"][0])


def _company(code, rank, plan, reviews, disclosures):
    financials = reviews[code]
    industry = industry_review(code, plan["groups"].get(code), reviews, disclosures)
    events = disclosures[code]
    conflicts = financials["conflicts"] + events["conflicts"]
    gaps = financials["gaps"] + industry["gaps"] + events["gaps"]
    try:
        valuation = _valuation(code, plan, financials, conflicts)
    except ValueError as error:
        gaps.append(str(error))
        valuation = None
    return {
        "symbol": code, "rank": rank,
        "status": "conflict" if conflicts else "partial" if gaps else "review_required",
        "financials": financials, "industry": industry, "disclosures": events, "valuation": valuation,
        "conflicts": conflicts, "gaps": gaps,
    }


def analyze(result: dict, brief: dict, *, data=None) -> dict:
    """Pass either screen or holdout output. An offline bundle never falls back to the network."""
    selection = read_selection(result)
    plan = parse_brief(brief, selection)
    if data is None:
        if plan["synthetic"]:
            raise ValueError("合成名单仅用于离线验证，不可混入在线披露")
    elif not isinstance(data, dict) or not all(isinstance(data.get(k), dict)
                                              for k in ("financials", "announcements")):
        raise ValueError("离线研究须提供 financials 和 announcements 两个对象")

    with localcontext() as context:
        context.prec, context.rounding = 48, ROUND_HALF_UP
        # Fetch each reporting period only once per symbol. Peer calculations use unrounded inputs.
        reviews = {s: financial_review(s, plan, data) for s in plan["symbols"]}
        disclosures = {s: _events(s, plan, data) for s in selection["selected"]}
        companies = [_company(s, i, plan, reviews, disclosures)
                     for i, s in enumerate(selection["selected"], 1)]
        for review in reviews.values():
            review["metrics"] = {k: float(round(v, 6)) for k, v in review["metrics"].items()}

    as_of = plan["as_of"].isoformat()
    warnings = [
        "财务摘要按单一数据源处理。复核差异在容差内也不能证明来源独立，须查正式报告、附注与更正稿。",
        "同业比较只代表指定样本。公告分类仅依据标题，不证明事项已实施或产生实际损益。",
        "研究结果不能替代财报精读、独立估值复核或投资判断。",
    ]
    if as_of != selection["as_of"]:
        warnings.append("这是选股后的跟踪研究，新增证据不能用于解释或重选当时的入选名单。")
    output = {
        "method": "joint-review-v1", "selection": selection, "as_of": as_of,
        "evidence_through": plan["through"], "period": plan["periods"][0],
        "comparison_period": plan["periods"][1], "synthetic": plan["synthetic"],
        "companies": companies,
        "peer_financials": {s: r for s, r in reviews.items() if s not in selection["selected"]},
        "warnings": warnings,
    }
    output["run_sha256"] = fingerprint(output)
    return output
