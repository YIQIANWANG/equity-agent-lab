"""Explicit per-task selection, a reversible validation pass, and a single atomic receipt."""
import sqlite3
from datetime import datetime
from typing import Literal

from pydantic import Field, StrictBool, ValidationError

from ..backtest.data import fingerprint
from ..market import SHANGHAI
from . import strategies
from .reports import check_research_text
from .store import Conflict
from .theses import Input, Key

NAMES = {"report":"研究报告", "thesis":"投资论点", "event":"复核计划",
         "pool":"研究候选池", "chain":"产业链", "strategy":"策略版本"}
EDITS = {"report":{"title","excerpt"}, "thesis":{"hypothesis","support","opposition","invalid_if","review_on"},
         "chain":{"chain_side","chain_mechanism","chain_uncertainty"}, "event":{"event_text"},
         "pool":{"hypothesis","invalid_if"}, "strategy":{"strategy_name"}}


class EvidenceSelection(Input):
    index: int = Field(ge=0, strict=True)
    side: Literal["support", "opposition", "context"]


class Selection(Input):
    task_id: Key
    digest: Key
    epoch: int = Field(gt=0)
    selected: list[Literal["report","thesis","event","pool","chain","strategy"]] = Field(min_length=1,max_length=5)
    edits: dict[str,str] = Field(default_factory=dict,max_length=16)
    evidence: list[EvidenceSelection] = Field(default_factory=list, max_length=12)


class Confirm(Selection):
    approval: Key
    authorized: StrictBool


def receipt(row):
    return {"task_id":row["id"], "saved":row["saved"]}


def materials(chat, data):
    item = dict(data)
    saved = chat.store.find("archives", data["id"])
    if saved:
        from .task_reviews import latest
        item["archive"] = dict(receipt(saved),review_id=latest(chat.store,saved["saved"].get("thesis")))
    elif data["status"] == "done":
        if data["id"] in chat.drafts:
            item["draft"] = chat.drafts[data["id"]]
        if data["id"] in chat.experiments:
            item["strategy"] = chat.experiments[data["id"]]
    return item


def _summary(tx, saved):
    lines = []
    if "report" in saved:
        row = tx.get("reports",saved["report"])
        lines.extend(["报告标题 · "+row["title"],row["excerpt"],row["source"]])
    if "thesis" in saved:
        row = tx.get("theses",saved["thesis"])
        lines.extend(["研究论点 · "+row["hypothesis"], "失效条件 · "+row["invalid_if"],"复核日 · "+row["review_on"]])
        for name,label in (("support","支持"),("opposition","反方"),("context","背景")):
            for ref in row.get(name, []):
                lines.append(f"{label}证据 · {ref['date']} · {ref['text']}（{ref['source']}）")
            if row.get(name+"_note"):
                lines.append(label+"待核观点 · "+row[name+"_note"])
            if row.get(name+"_gap"):
                lines.append(label+"缺口 · "+row[name+"_gap"])
    if "event" in saved:
        row = tx.get("events",saved["event"])
        lines.append(f"复核计划 · {row['date']} · {row['text']}（{row['source']}）")
    if "chain" in saved:
        relation = tx.get("chains",saved["chain"])["relations"][0]
        lines.append(f"待核 · {relation['upstream']['name']} → {relation['downstream']['name']} · "
                     f"{relation['mechanism']} · {relation['uncertainty']}")
    if "pool" in saved:
        row = tx.get("pools",saved["pool"])
        lines.append(f"候选入池 · {row['symbol']} · {row['reason']} · 失效条件 {row['invalid_if']}")
    return lines


def _apply(chat, key, body, confirm):
    if confirm and not body.authorized:
        raise ValueError("请勾选授权后再保存")
    chat.check(key,"web",body.epoch)
    if chat.session(key).active:
        raise Conflict("请等当前会话完成")
    fields = body.model_dump(exclude={"authorized","approval"})
    selected = set(body.selected)
    # Omission keeps the previous request fingerprint and single-card flow.
    # An explicit empty list authorizes no cards, even on an exact text match.
    evidence = body.evidence if "evidence" in body.model_fields_set else None
    if evidence is None:
        fields.pop("evidence")
    elif "thesis" not in selected or len({item.index for item in evidence}) != len(evidence):
        raise ValueError("请选择投资论点，同一条证据只能选择一次")
    if len(selected) != len(body.selected) or set(body.edits) - set.union(*(EDITS[k] for k in selected)):
        raise ValueError("项目重复或包含未选中的编辑字段")
    request = fingerprint([key,fields])
    with chat.store.atomic(dry_run=not confirm) as tx:
        previous = tx.find("archives",body.task_id)
        if previous:
            if confirm and (previous["request"],previous["approval"]) == (request,body.approval):
                return receipt(previous)
            raise Conflict("此任务已归档，请查看回执")
        row = next((r for r in tx.session_turns(key) if r.get("task",{}).get("id")==body.task_id),None)
        if not row or row["task"]["status"] != "done":
            raise Conflict("找不到本会话中的成功任务")
        turn = row["id"].split("/",1)[1]
        is_strategy = row["task"]["kind"] == "strategy"
        draft = (chat.experiments if is_strategy else chat.drafts).get(body.task_id)
        if (not draft or draft["digest"] != body.digest or
                fingerprint([body.task_id,{k:v for k,v in draft.items() if k!="digest"}]) != body.digest):
            raise Conflict("草稿已失效，请重新生成并核对")
        if any(len(v)>4000 for v in body.edits.values()):
            raise ValueError("编辑内容过长")
        summary = [NAMES[k] for k in body.selected]
        if is_strategy:
            if selected != {"strategy"} or not draft.get("definition"):
                raise ValueError("需要完整的策略定义")
            spec = draft["definition"].copy()
            if "strategy_name" in body.edits:
                spec["name"] = body.edits["strategy_name"]
            check_research_text(spec["name"])
            saved = {"strategy": strategies.create_strategy(tx,spec)["id"]}
            summary.append(f"策略 {spec['name']} v{spec['version']}。不保存计算结果或运行实验。")
        else:
            from . import archive_items
            if ("strategy" in selected or "thesis" in selected and "report" not in selected
                    or "event" in selected and "thesis" not in selected):
                raise ValueError("请同时选择论点的来源报告及事件对应的论点")
            if (row["task"]["kind"] != "company" or row["task"].get("ambiguous")
                    or row["task"].get("symbol") != draft["symbol"]):
                raise Conflict("任务与草稿的研究标的不一致")
            saved = archive_items.save(tx,chat,key,turn,body.task_id,draft,selected,body.edits,evidence)
            summary.extend(_summary(tx, saved))
        if set(saved) != selected:
            raise ValueError("保存项目与所选内容不一致")
        day = datetime.now(SHANGHAI).date().isoformat()
        approval = fingerprint([request, row["rev"], saved, summary, day])
        if not confirm:
            return {"approval": approval,"summary": summary}
        if approval != body.approval:
            raise Conflict("材料、授权或日期已变化，请重新预览")
        return receipt(tx.put("archives",body.task_id,{"session_id": key,"request": request,
                         "saved": saved,"approval": approval,"symbol": draft.get("symbol") if not is_strategy else None}))


def register(app,chat):
    def apply(key,body,confirm):
        try:
            return _apply(chat,key,body,confirm)
        except ValidationError:
            raise ValueError("材料格式不符合要求，请核对日期、长度和必填项") from None
        except sqlite3.Error:
            raise Conflict("本地写入未确认，请刷新核对回执") from None

    @app.get("/api/sessions/{key}/materials")
    async def history(key:str):
        chat.require_session(key)
        return [materials(chat,r["task"]) for r in chat.store.session_turns(key)
                if r.get("task",{}).get("kind") in ("company","strategy") and r["task"]["status"]=="done"]

    @app.post("/api/sessions/{key}/archive/preview")
    async def preview(key:str,body:Selection):
        return apply(key,body,False)

    @app.post("/api/sessions/{key}/archive/confirm")
    async def confirm(key:str,body:Confirm):
        return apply(key,body,True)
