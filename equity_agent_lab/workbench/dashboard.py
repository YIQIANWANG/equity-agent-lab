"""Read-only, Shanghai-time research overview with links to the original versions."""
import re
from datetime import datetime, timedelta
from itertools import zip_longest

from ..backtest.data import fingerprint
from . import chains, dashboard_ai, dashboard_results, events, pools, reports, retrospectives, reviews, theses
from . import store as records
from .reports import check_research_text
from .theses import _day, _local


_SOURCES = {
    "theses": "投资论点", "events": "事件", "briefs": "事件简报", "reviews": "投研评审",
    "retrospectives": "判断复盘", "chains": "产业链", "reports": "研究报告",
    "pools": "入池记录", "pool_closures": "出池记录", "pool_links": "入池关联",
    "strategies": "策略版本", "lab": "策略实验", "paper": "模拟账户",
    "dashboard_readings": "首页解读",
}
_INVALID = (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, RecursionError)
_EVENT = {"catalyst": "催化剂计划", "opposition": "新增反证", "support": "新增支持证据", "neutral": "核对结果"}
_DECISION = {"retain": "保留判断", "revise": "需要修订", "defer": "暂缓判断"}
_JUDGMENT = {"supported": "判断成立", "refuted": "判断失败", "unclear": "证据不足"}
_EXECUTION = {"as_planned": "按计划执行", "deviated": "执行有偏差", "unfilled": "未成交", "no_plan": "无执行计划"}


def _short(text, limit=90):
    check_research_text(text)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "…"


def _title(item):
    return f'{item["title"]} · v{item["version"]}'


def _card(kind, row, label, title, detail, **fields):
    check_research_text(title, detail)
    return dict(kind=kind, id=row["id"], updated=_local(row["updated"]).isoformat(),
                label=label, title=title, detail=detail, **fields)


def _recent(row):
    return _local(row["updated"]), row["kind"], row["id"]


class _Snapshot:
    """Resolve references from the same read, including when an account or judgment changes."""

    def __init__(self, store, at):
        self.root = store.root
        self.at = at
        self.since = at.date() - timedelta(days=6)
        self.skipped = set()
        raw = store.snapshot(*_SOURCES, skipped=self.skipped)
        self.fresh_strategies = not raw["strategies"] and not any(k == "strategies" for k, _ in self.skipped)
        self.data = {kind: {} for kind in raw}
        for kind, rows in raw.items():
            for row in rows:
                try:
                    stamp = datetime.fromisoformat(row["updated"])
                    if stamp.utcoffset() is None or not re.fullmatch("[0-9a-f]{64}", row["id"]):
                        raise ValueError
                    if stamp <= at:
                        self.data[kind][row["id"]] = row
                except _INVALID:
                    self.skipped.add((kind, row["id"]))

    def get(self, kind, key):
        return self.data[kind][key]

    def snapshot(self, *kinds):
        return {k: list(self.data[k].values()) for k in kinds}

    def validated(self, kind, project):
        for key, row in self.data[kind].items():
            try:
                item = project(row)
            except _INVALID:
                self.skipped.add((kind, key))
                continue
            yield item


def _judgments(view, due, changes, risks):
    def thesis_row(row):
        t = theses._public(row)
        _day(t["review_on"])
        # Formatting and truncation can turn otherwise valid text into a credential-like string.
        check_research_text(t["title"], t["invalid_if"], _title(t), _short(t["hypothesis"]))
        return t

    versions = {t["id"]: t for t in view.validated("theses", thesis_row)}
    latest = {}
    for t in versions.values():
        if t["version"] > latest.get(t["series_id"], 0):
            latest[t["series_id"]] = t["version"]
    current = {t["id"] for t in versions.values() if t["version"] == latest[t["series_id"]]
               and ("theses", theses._key(t["series_id"], t["version"] + 1)) not in view.skipped}

    def archive(row):
        item = retrospectives._detail(view, row, row["id"])
        t = versions[item["thesis_id"]]
        summary = f'{_JUDGMENT[item["judgment"]]} · {_EXECUTION[item["execution"]]}'
        detail = summary + " · " + _short(item["unfilled_reason"] or item["outcome"])
        return _card("retrospective", row, "判断复盘", _title(t), detail, thesis_id=t["id"])

    for item in view.validated("retrospectives", archive):
        current.discard(item["thesis_id"])
        row = view.get("retrospectives", item["id"])
        if _local(item["updated"]).date() >= view.since:
            changes.append(item)
            if row["judgment"] == "refuted" or row["execution"] in ("deviated", "unfilled"):
                risks.append(item)
    for t in versions.values():
        if _local(t["updated"]).date() >= view.since:
            changes.append(_card("thesis", t, "新论点" if t["version"] == 1 else "论点修订",
                                 _title(t), _short(t["hypothesis"])))
        if ("retrospectives", retrospectives._key(t["id"])) in view.skipped:
            current.discard(t["id"])
        if t["id"] not in current:
            continue
        days = (view.at.date() - _day(t["review_on"])).days
        if days >= 0:
            due.append(_card("thesis", t, f"逾期 {days} 天" if days else "今日到期", _title(t),
                             f'复核日 {t["review_on"]} · {_short(t["hypothesis"])}', due_on=t["review_on"]))
    return versions, current


def _evidence(view, versions, current, changes, risks):
    def event(row):
        item = events._checked("events", row)
        t = versions[item["thesis_id"]]
        saved = _local(item["updated"])
        if saved < _local(t["updated"]):
            raise ValueError
        plan = item["kind"] == "catalyst"
        if not plan and _day(item["date"]) > saved.date():
            raise ValueError
        if item["catalyst_id"]:
            original = events._checked("events", view.get("events", item["catalyst_id"]))
            if (original["kind"] != "catalyst" or original["thesis_id"] != t["id"]
                    or _local(original["updated"]) > saved):
                raise ValueError
        date = _day(item["date"])
        text = f'{"计划日" if plan else "可得日"} {date} · {_short(item["text"])} · {_short(item["source"], 55)}'
        return item, _card("event", item, _EVENT[item["kind"]], _title(t), text, thesis_id=t["id"])

    entries = list(view.validated("events", event))
    resolved = {row["catalyst_id"] for row, _ in entries if row["catalyst_id"]}
    for item, card in entries:
        changes.append(card)
        if item["kind"] == "catalyst" and item["id"] not in resolved and _day(item["date"]) <= view.at.date():
            risks.append(dict(card, label="计划待核对"))
        if item["kind"] == "opposition" and item["thesis_id"] in current:
            risks.append(dict(card, label="反证待核实"))

    def brief(row):
        _, data = events.brief_context(view, row["id"])
        t = versions[row["thesis_id"]]
        return _card("brief", row, "事件简报", _title(t),
                     f'第 {data["version"]} 期 · {len(data["events"])} 条事件', thesis_id=t["id"])

    changes.extend(view.validated("briefs", brief))


def _reviews(view, versions, current, changes, risks):
    def read(row):
        reviews._checked(row, row["id"])
        if row["status"] not in ("ready", "confirmed"):
            return None
        item = reviews._public(view, row)
        t = versions[item["thesis_id"]]
        if item["status"] == "ready":
            checks = item["result"]["checks"]
            detail = f'本地核对发现 {len(checks["conflicts"])} 项分歧、{len(checks["gaps"])} 项证据缺口'
            return _card("review", item, "评审待确认", _title(t), detail, thesis_id=t["id"])
        decision = item["confirmation"]
        if decision["updated"] != item["updated"]:
            raise ValueError
        return _card("review", item, _DECISION[decision["decision"]], _title(t),
                     _short(decision["note"]), thesis_id=t["id"])

    latest = {}
    for card in view.validated("reviews", read):
        if not card:
            continue
        row = view.get("reviews", card["id"])
        if row["status"] == "ready":
            risks.append(card)
        else:
            changes.append(card)
            key = card["thesis_id"]
            if key in current and (key not in latest or _recent(card) > _recent(latest[key])):
                latest[key] = card
    risks.extend(card for card in latest.values()
                 if view.get("reviews", card["id"])["confirmation"]["decision"] != "retain")


def _research(view, changes, risks):
    def report(row):
        item = reports._public(row)
        day = _day(item["evidence_date"])
        if day > _local(row["updated"]).date():
            raise ValueError
        return _card("report", item, "报告归档", _title(item), f'证据日 {day} · {_short(item["source"])}')

    def chain(row):
        item = chains._visible(row, row["id"], view.at)
        return _card("chain", item, "产业链研究", _title(item),
                     f'{len(item["relations"])} 条关系 · {_short(item["scope"])}')

    changes.extend(view.validated("reports", report))
    changes.extend(view.validated("chains", chain))
    # Do not present an entry as active if another record in its lifecycle is damaged.
    try:
        if any(kind.startswith("pool") for kind, _ in view.skipped):
            return
        items = pools._snapshot(view, view.at)
        for item in items.values():
            ref = item["strategy"]
            group = f'策略观察 · {ref["name"]} v{ref["version"]}' if ref else "研究候选"
            title = f'{item["symbol"]} · {group} · 第 {item["version"]} 轮'
            end = item["closed"]
            if end:
                card = _card("pool", dict(item, updated=end["updated"]),
                             "观察失效" if end["action"] == "invalidate" else "已移出", title, _short(end["reason"]))
                if end["action"] == "invalidate" and _local(end["updated"]).date() >= view.since:
                    risks.append(card)
            else:
                card = _card("pool", dict(item, updated=item["entered_at"]), "新入池",
                             title, _short(item["trigger"] or item["reason"]))
            changes.append(card)
    except _INVALID:
        view.skipped.add(("pools", None))


def _brief(data, today):
    # Alternate sections so a busy event feed cannot crowd out experiments and pending decisions.
    sections = ("待复核论点", "风险线索", "近 7 日变化", "历史验证", "前向模拟", "其他成果")
    groups = (data[k] for k in ("due", "risks", "changes", "history", "paper", "other"))
    facts, seen = [], set()
    for row in zip_longest(*groups):
        for section, card in zip(sections, row):
            if not card or (card["kind"], card["id"]) in seen:
                continue
            seen.add((card["kind"], card["id"]))
            fact = {k: card[k] for k in ("kind", "id", "title", "label", "detail", "updated",
                                         "synthetic", "return_pct") if k in card}
            facts.append(dict(fact, ref=f"S{len(facts) + 1}", section=section))
            if len(facts) == 8:
                break
        if len(facts) == 8:
            break
    return dict(facts=facts, digest=fingerprint([today.isoformat(), facts]))


def overview(store):
    at = _local(records.now())
    view = _Snapshot(store, at)
    due, risks, changes = [], [], []
    versions, current = _judgments(view, due, changes, risks)
    _evidence(view, versions, current, changes, risks)
    _reviews(view, versions, current, changes, risks)
    _research(view, changes, risks)
    results = dashboard_results.collect(view)
    # A reading never feeds its own next prompt or changes the dashboard digest.
    readings = sorted(view.validated("dashboard_readings", dashboard_ai.reading),
                      key=lambda item: (item["updated"], item["id"]), reverse=True)
    warnings = results["warnings"]
    for kind, label in _SOURCES.items():
        if any(source == kind for source, _ in view.skipped):
            warnings.append(f"部分{label}校验失败，对应条目或关联信息可能缺失。")
    data = dict(as_of=at.isoformat(), since=view.since.isoformat(), readings=readings[:20],
                due=sorted(due, key=lambda r: (r["due_on"], r["id"])),
                risks=sorted(risks, key=_recent, reverse=True),
                changes=sorted((r for r in changes if _local(r["updated"]).date() >= view.since),
                               key=_recent, reverse=True), **results)
    data["brief"] = _brief(data, at.date())
    return data


def register(app, chat):
    @app.get("/api/dashboard")
    def dashboard():
        return overview(chat.store)

    dashboard_ai.register(app, chat, lambda: overview(chat.store)["brief"])
