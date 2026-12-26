"""Explicit, independently authorized actions for a single archived thesis version."""
from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Literal

from pydantic import Field, StrictBool, ValidationError, model_validator

from ..backtest import parse_strategy
from ..backtest.data import fingerprint
from ..market.common import parse_symbol
from . import jobs, paper, screening, strategies, theses, watch
from . import store as records
from .store import Conflict


class Preview(theses.Input):
    task_id: theses.Key
    epoch: int = Field(gt=0)
    action: Literal["watch", "paper", "job"]
    strategy_id: theses.Key | None = None
    at: str | None = Field(None, pattern=r"^(?:15:[3-5][0-9]|1[6-9]:[0-5][0-9]|2[0-3]:[0-5][0-9])$")

    @model_validator(mode="after")
    def selection(self):
        if (self.action == "paper") != (self.strategy_id is not None):
            raise ValueError("模拟必须指定策略版本，其他操作不接受策略")
        if self.at is not None and self.action != "job":
            raise ValueError("只有定时任务可以选择收盘时间")
        return self


class Confirm(Preview):
    authorized: StrictBool
    approval: theses.Key


def _job(thesis, symbol, at):
    known = theses._local(thesis["updated"]).date()
    # Signal history may precede the thesis. Membership can never do so.
    plan = {"schema_version": 1, "as_of": known.isoformat(), "history_start": (known - timedelta(days=89)).isoformat(),
            "universe": {"source": thesis["id"], "known_on": known.isoformat(), "expected_count": 1,
                         "members": [{"symbol": symbol, "since": known.isoformat()}]},
            "lookback": 20, "filters": {}, "rank_by": [{"factor": "momentum_pct", "order": "desc"}], "top_n": 1}
    screening.check(plan, 90)
    return jobs.Job(name=f"{symbol} 收盘跟踪", at=at or "16:00", window_days=90, plan=plan, analyze=False)


def _apply(chat, key, body, *, confirm):
    if confirm and not body.authorized:
        raise ValueError("请单独确认本次跟踪操作")
    chat.check(key, "web", body.epoch)
    action = body.action
    ref = fingerprint(["followup", key, body.task_id, action])
    request = fingerprint(body.model_dump(exclude={"authorized", "approval"}))
    with chat.store.atomic(dry_run=not confirm) as tx:
        session = tx.get("sessions", key)
        if session.get("owner", "web") != "web" or session.get("epoch", 1) != body.epoch:
            raise Conflict("会话控制权已变化，请重新预览")
        archive = tx.get("archives", body.task_id)
        saved = archive["saved"]
        if archive["session_id"] != key or not saved.get("thesis") or not archive.get("symbol"):
            raise Conflict("须选择当前会话已归档的公司论点")
        prior = tx.find("followups", ref)
        # Only a replay of a completed action may read a retired thesis.
        load = theses.get_thesis if confirm and prior else theses.require_active
        thesis = load(tx, saved["thesis"])
        symbol = parse_symbol(archive["symbol"]).canonical
        now = theses._local(records.now())
        if (thesis["origin"]["kind"] != "report" or thesis["origin"]["id"] != saved.get("report")
                or theses._local(thesis["updated"]) > now):
            raise Conflict("论点版本或来源不匹配")
        due = theses._day(thesis["review_on"]) <= now.date()
        summary = [f"{symbol} · {thesis['title']} v{thesis['version']}", "跟踪理由 · " + thesis["hypothesis"],
                   "失效条件 · " + thesis["invalid_if"],
                   f"复核日 {thesis['review_on']} · " + ("已到期，待复核" if due else "未到复核日")]
        if confirm and prior:
            if (prior["request"], prior["approval"]) != (request, body.approval):
                raise Conflict("本任务已确认同类操作，请查看原记录")
            if action == "watch" and tx.get("watch", prior["target"]).get("deleted"):
                raise Conflict("原追踪已删除，不会重新创建")
            return {"id": prior["target"], "action": action}

        if action == "watch":
            params = watch.Create(symbol=symbol, reason=thesis["hypothesis"], invalid_if=thesis["invalid_if"],
                                  metrics=["price", "change_pct"])
            kind, target = "watch", fingerprint(["watch", symbol])
            definition = params.model_dump()
            summary.append("加入股票追踪，关注价格与涨跌幅。不会自动抓取或保存行情。")
        elif action == "paper":
            definition = strategies._public(tx.get("strategies", body.strategy_id))
            spec = parse_strategy({k: v for k, v in definition.items() if k != "id"})
            spec.check_universe(symbol, now.date().isoformat())
            start = now.date() + timedelta(days=int(now.time() >= paper._CLOSE))
            kind, target = "paper", fingerprint(["paper", body.strategy_id, symbol])
            summary += [f"前向模拟 · {spec.name} v{spec.version} · 初始现金 {spec.initial_cash} 元",
                        f"从 {start} 起按交易日推进，不回填历史业绩，不下单。"]
        else:
            params = _job(thesis, symbol, body.at)
            kind, target = "jobs", jobs.job_id(params)
            definition = params.model_dump()
            summary += [(f"工作日上海时间 {params.at} · 收盘筛选，股票池仅含 {symbol}，"
                        f"自 {params.plan['universe']['known_on']} 起可得。"),
                        "滚动 90 个自然日，按 20 个交易日区间动量降序取前 1 名，无额外阈值。",
                        "创建后停用，不调用模型。需要时到定时任务页单独开启。"]

        if prior and prior["target"] != target:
            raise Conflict("本任务已按其他参数创建同类记录，请核对原策略版本或任务时间")
        current = tx.find(kind, target)
        if prior and (not current or current.get("deleted")):
            raise Conflict("原跟踪记录已移除，本任务不会自动恢复。请在目标页面单独操作。")
        existing = target if current and not current.get("deleted") else None
        if existing:
            # Do not describe a proposed creation as the state of a previously
            # edited watch, enabled job, or already settled paper account.
            summary = summary[:4] + ["已有同一目标的记录，不能重复创建或覆盖。请打开原记录核对当前状态。"]
        approval = fingerprint(["followup", ref, request, archive["approval"], thesis["digest"], symbol,
                                now.date().isoformat(), definition, summary, current and current["rev"]])
        if not confirm:
            return {"approval": approval, "action": action, "symbol": symbol, "review_on": thesis["review_on"],
                    "due": due, "summary": summary, "existing": existing}
        if existing or body.approval != approval:
            raise Conflict("记录已存在或跟踪参数已变化，请重新预览")
        if action == "watch":
            created = watch.create_watch(tx, params)
        elif action == "paper":
            created = paper.activate(tx, body.strategy_id, symbol, now=now)
        else:
            created = jobs.create_job(tx, chat, params)
        if created["id"] != target:
            raise Conflict("目标记录与授权不一致")
        tx.put("followups", ref, {"action": action, "target": target, "task_id": body.task_id, "session_id": key,
                                     "thesis_id": thesis["id"], "request": request, "approval": approval})
        return {"id": target, "action": action}


def register(app, chat):
    def apply(key, body, confirm):
        try:
            return _apply(chat, key, body, confirm=confirm)
        except ValidationError:
            raise ValueError("跟踪条件不完整，请核对参数") from None
        except sqlite3.Error:
            raise Conflict("未确认保存结果，请核对跟踪记录后重试") from None

    @app.post("/api/sessions/{key}/followup/preview")
    async def preview(key: str, body: Preview):
        return apply(key, body, False)

    @app.post("/api/sessions/{key}/followup/confirm")
    async def confirm(key: str, body: Confirm):
        return apply(key, body, True)
