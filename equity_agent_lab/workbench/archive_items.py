"""Persist selected company material using the caller's transaction and original versioned services."""
from ..market.common import parse_symbol
from . import chains, drafts, events, pools, reports, theses
from . import store as records

KINDS = {"report", "thesis", "event", "chain", "pool"}
FIELDS = {"title", "excerpt", "hypothesis", "support", "opposition", "invalid_if", "review_on",
          "event_text", "chain_side", "chain_mechanism", "chain_uncertainty"}


def _reference(facts, symbol, today):
    # A report can contain multiple judgments. Identify a specific lead, never
    # attribute the whole conclusion (or both sides) to the first source.
    eligible = []
    for fact in facts:
        try:
            _card(fact, symbol, today, lead=True)
        except ValueError:
            continue  # A bad unselected lead cannot veto the other sources.
        eligible.append(fact)
    if not eligible:
        raise ValueError("没有可用的非冲突研究线索")
    card = max(eligible, key=lambda f: (f["date"], f["state"] == "ok"))
    source = f"本轮核查线索（{card['date']}）· {card['source']}"
    if len(source) + len(card["text"]) + 3 <= 500:
        source += " · " + card["text"]
    return card["date"], source


def _card(fact, symbol, today, *, lead=False):
    states = ("ok", "partial") if lead else ("ok",)
    if not isinstance(fact, dict) or fact.get("state") not in states or fact.get("symbol", symbol) != symbol:
        raise ValueError("只能选择当前标的已取得的证据")
    item = theses.Evidence(text=fact.get("text"), source=fact.get("source"), date=fact.get("date"))
    reports.check_research_text(item.text, item.source)
    for text in (item.source, item.text):
        codes = drafts.resolve_codes(text)
        if codes is None or codes - {symbol}:
            raise ValueError("证据包含冲突的证券代码")
    if theses._day(item.date) > today:
        raise ValueError("证据可得日不能晚于上海今天")
    return item


def _evidence(side, value, draft, edits, today):
    # Require an explicit, unambiguous match with the selected fact. Never
    # infer sentiment or reuse a nearby title's provenance for model prose.
    matches = [f for f in draft["facts"] if f["state"] == "ok" and value == f["text"]]
    if side in edits and len(matches) == 1:
        return [_card(matches[0], draft["symbol"], today)], ""
    return [], "待核观点，尚缺对应证据。" + value if value else "尚未提供可核对的证据。"


def save(store, chat, session_id, turn, task_id, draft, selected: set[str], edits: dict, evidence=None) -> dict:
    """Called only after request authorization, from both dry-run and commit."""
    if not selected or selected - KINDS or edits.keys() - FIELDS:
        raise ValueError("请选择有效公司材料，不能添加未授权字段")
    if "thesis" in selected and "report" not in selected:
        raise ValueError("归档论点须同时选择来源报告")
    if "event" in selected and "thesis" not in selected:
        raise ValueError("保存复核计划须同时选择论点")
    symbol = parse_symbol(draft["symbol"]).canonical
    today = theses._local(records.now()).date()

    def field(key, default="", *, optional=False):
        value = edits.get(key, draft.get(key, default))
        if not isinstance(value, str) or (not optional and not value.strip()):
            raise ValueError("请补齐所选材料的必填字段")
        if value.strip():
            reports.check_research_text(value)
            codes = drafts.resolve_codes(value)
            if codes is None or codes - {symbol}:
                raise ValueError("材料包含冲突的证券代码")
        return value.strip()

    facts = draft["facts"]
    sides = {"support": [], "opposition": [], "context": []}
    if evidence is not None:
        for item in evidence:
            if item.index >= len(facts):
                raise ValueError("请选择原草稿中的证据")
            sides[item.side].append(_card(facts[item.index], symbol, today))
    ids = {}
    if "report" in selected:
        day, source = _reference([facts[item.index] for item in evidence] if evidence else facts, symbol, today)
        request = reports.Archive(session_id=session_id, turn=turn, title=field("title"),
                                  excerpt=field("excerpt"), evidence_date=day, source=source, authorized=True)
        saved = reports._archive(store, chat, request)
        ids["report"] = saved["id"]
    if "thesis" in selected:
        notes = {}
        for side in ("support", "opposition"):
            value = field(side, optional=True)
            if evidence is None:
                sides[side], notes[side + "_gap"] = _evidence(side, value, draft, edits, today)
            else:
                # A model's interpretation is never promoted to evidence by selecting a related card.
                notes[side + "_note"] = value
                if not sides[side]:
                    notes[side + "_gap"] = "尚未选择该方向的证据。"
        request = theses.Thesis(
            request_id=task_id, origin=theses.Origin(kind="report", id=saved["id"], version=saved["version"]),
            title=saved["title"], hypothesis=field("hypothesis"), invalid_if=field("invalid_if"),
            review_on=field("review_on"), **sides, **notes, authorized=True)
        ids["thesis"] = theses._save(store, request)["id"]
    if "event" in selected:
        event = draft.get("event")
        if not event or not any(f["kind"] in ("announcements", "originals") and f["state"] != "conflict"
                                and all(f[k] == event[k] for k in ("date", "text", "source"))
                                for f in draft["facts"]):
            raise ValueError("没有匹配的非冲突公告线索，不能生成复核计划")
        text = field("event_text", event["text"])
        request = events.Event(thesis_id=ids["thesis"], kind="catalyst", date=field("review_on"),
                               text=text, source=f"待复核 · {event['date']} · {event['source']}", authorized=True)
        _, item = events._save(store, request)
        ids["event"] = item["id"]
    if "chain" in selected:
        chain, side = draft.get("chain"), edits.get("chain_side")
        if not chain or side not in ("upstream", "downstream"):
            raise ValueError("保存产业链须有草稿，并明确本公司位于上游还是下游")
        stages = {k: chain[k] for k in ("upstream", "downstream")}
        reports.check_research_text(*stages.values())
        nodes = {key: chains.Node(kind="stage", name=name) for key, name in stages.items()}
        nodes[side] = chains.Node(kind="company", name=symbol, symbol=symbol)
        relation = chains.Relation(
            **nodes, mechanism=field("chain_mechanism", chain["mechanism"]),
            uncertainty=field("chain_uncertainty", chain["uncertainty"]), confidence="unverified",
            date=today.isoformat(), source=f"用户确认的待核传导假设 · 研究任务 {task_id}",
            thesis_id=ids.get("thesis"))
        request = chains.Chain(request_id=task_id, title=f"{symbol} 产业链",
                               scope=f"上游 {stages['upstream']} · 下游 {stages['downstream']}",
                               relations=[relation], authorized=True)
        ids["chain"] = chains._save(store, request)["id"]
    if "pool" in selected:
        request = pools.Enter(pool="research", symbol=symbol, reason=field("hypothesis"),
                              invalid_if=field("invalid_if"), source=f"用户确认的研究假设 · 研究任务 {task_id}",
                              authorized=True)
        ids["pool"] = pools._enter(store, request)["item"]["id"]
    return ids
