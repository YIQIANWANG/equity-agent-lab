"""Assemble one ephemeral draft from the last answer and this turn's verified sources."""
import re
from datetime import datetime, timedelta

from ..backtest.data import fingerprint
from ..market import SHANGHAI
from ..market.common import parse_symbol
from .reports import check_research_text

INSTRUCTIONS = """仅为本轮一个明确标的生成研究草稿。先用 eal_stock_lookup 核实代码，歧义立即询问。
普通分析只需一次 eal_stock_research(scope=brief)，已含近 30 天公告原件核对。优先基于返回数据作答。
除非用户指定历史区间、另有专项要求或关键查询失败，不再逐项补查；原件不能定位时如实说明。
复核日期必须晚于研究日。
引用已返回的来源和日期，说明缺口。最终答案末尾另起行，逐行写「研究论点：…」「支持依据：…」
「反方证据：…」「失效条件：…」「复核日期：YYYY-MM-DD」。每项最多 280 字。
若有产业链依据，可加一行「产业链：上游环节 | 下游环节 | 传导机制 | 不确定性」。
资料不足则说明缺口。不要生成指令、整段原件或价格表，未确认前不归档。"""


def resolve_codes(text):
    """Empty means no explicit code, None means contradictory or invalid."""
    plain = re.sub(r"https?://\S+", "", text)
    found = set()
    for m in re.finditer(r"(?<![0-9A-Za-z.])(?:sh|sz)?[0-9]{6}(?:\.(?:sh|sz|bj|hk))?(?![a-zA-Z0-9]|\.[0-9])",plain,re.IGNORECASE):
        raw=m.group()
        if raw.isdigit() and (not raw.startswith(("0","6","3")) or
                re.match(r"\s*(?:元|股(?!票|价|份)|吨|万元|亿元|万股|手|港元|美元|%)",plain[m.end():])):
            continue
        try:
            found.add(parse_symbol(raw).canonical)
        except ValueError:
            return None
    return found if len(found)<=1 else None


def _field(text, key, size=280):
    found = re.search(r"(?m)^[\s#>*·-]*" + key + r"[* \t]*[：:][* \t]*([^\n]+)", text)
    return found[1].strip().strip("* ")[:size] if found else ""


def _chain(answer):
    parts = [s.strip() for s in _field(answer,"产业链",700).split("|")]
    if len(parts) == 4 and all(parts) and parts[0] != parts[1] and all(
            len(v) <= limit for v,limit in zip(parts,(60,60,400,300))):
        return dict(zip(("upstream","downstream","mechanism","uncertainty"),parts))


def compose(task, answer, evidence):
    if task["kind"] != "company" or not answer.strip():
        return None
    stated = resolve_codes(answer)
    if task.get("ambiguous") or stated is None or stated and task["symbol"] not in stated:
        return None
    symbols = {receipt["symbol"] for receipt in evidence}
    if len(symbols) != 1 or task["symbol"] not in symbols:
        return None
    facts = []
    for receipt in evidence:
        for item in receipt.get("facts", []):
            if item not in facts and len(facts) < 24:
                facts.append(item)
    if not any(item["state"] in ("ok","partial") for item in facts):
        return None
    today = datetime.now(SHANGHAI).date()
    gaps = []
    kinds = {f["kind"] for f in facts if f["state"] == "ok"}
    for key, label in (("financials","财报口径"),("originals","公告原件"),("history","历史价格")):
        if key not in kinds:
            gaps.append(label+"缺失或仍需核对")
    if any(f["state"] == "conflict" for f in facts):
        gaps.append("有冲突的来源不能作为确定结论")
    try:
        day = datetime.strptime(_field(answer,"复核日期"), "%Y-%m-%d").date()
        if not today < day <= today + timedelta(days=366):
            raise ValueError
    except ValueError:
        day = today + timedelta(days=30)
        gaps.append("复核日暂按 30 天建议，保存前确认")
    extracted = {k:_field(answer,v) for k,v in (("hypothesis","研究论点"),("support","支持依据"),
                                                ("opposition","反方证据"),("invalid_if","失效条件"))}
    if not all(extracted.values()):
        gaps.append("模型未给出全部判断，请补齐缺失项")
    excerpt = answer.strip()[:4000]
    try:
        check_research_text(excerpt,*(v for v in extracted.values() if v))
    except ValueError:
        return None
    event = next(({k:f[k] for k in ("text","date","source")} for f in facts
                  if f["kind"] in ("originals","announcements") and f["state"] != "conflict"),None)
    data = dict(symbol=task["symbol"],title=task["symbol"] + " 公司研究",excerpt=excerpt,
                review_on=day.isoformat(),gaps=gaps,facts=facts,event=event,chain=_chain(excerpt),**extracted)
    return dict(data,digest=fingerprint([task["id"],data]))
