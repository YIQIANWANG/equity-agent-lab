"""Explicitly saved chart projections share M2/M3 experiment identifiers."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .. import storage
from ..backtest import parse_strategy, run_backtest
from ..backtest.data import fingerprint
from ..periodic.history import has_offline_inputs
from ..research import validate
from ..strategy_inputs import online_history
from .context import visible_record
from .store import Conflict
from .strategies import strategy


def plan_template():
    """Only the plan schema and editable factor settings. Never invent historical membership."""
    return {"schema_version": 1, "history_start": "", "as_of": "",
            "universe": {"source": "", "known_on": "", "expected_count": 1,
                         "members": [{"symbol": "", "since": ""}]},
            "lookback": 3, "filters": {}, "rank_by": [{"factor": "momentum_pct", "order": "desc"}], "top_n": 1}


class Experiment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["single", "portfolio"]
    source: Literal["online"]
    strategies: list[str] = Field(min_length=1)
    save: StrictBool = False
    symbol: str | None = None
    start: str | None = None
    end: str | None = None
    plan: dict | None = None
    train_end: str | None = None
    benchmark: str | None = None


def _compute(store, req):
    fields = {k for k in ("symbol", "start", "end", "plan", "train_end", "benchmark")
              if getattr(req, k) is not None}
    needed = {"symbol", "start", "end"} if req.mode == "single" else {"plan", "train_end", "end", "benchmark"}
    if fields != needed:
        raise ValueError("请核对验证参数，不能混用不同模式的字段")
    specs = [strategy(store, key) for key in req.strategies]
    for spec in specs:
        spec.pop("id")
    if req.mode == "single":
        if len(specs) != 1:
            raise ValueError("单股验证只能使用一个策略版本")
        spec = specs[0]
        parsed = parse_strategy(spec)
        history = online_history(parsed, req.symbol, req.start, req.end)
        result = run_backtest(parsed, history)
        curve = [{"date": p["date"], "nav": p["equity"] / spec["initial_cash"]}
                 for p in result["equity_curve"]]
        trace = {"phase": "single", "name": spec["name"], "version": spec["version"],
                 "metrics": result["metrics"], "curve": curve,
                 "orders": [dict(o, symbol=result["symbol"]) for o in result["orders"]]}
        return storage.backtest_record(result), [trace]
    traces = []
    result = validate(req.plan, specs, train_end=req.train_end, end=req.end,
                      benchmark=req.benchmark, traces=traces)
    return storage.research_record(result), traces


def experiment(store, req):
    summary, traces = _compute(store, req)
    if has_offline_inputs(summary):
        raise ValueError("历史验证仅接受真实行情，请核对数据来源")
    key = summary["run_sha256"]
    if req.save:
        save = storage.save_backtest if req.mode == "single" else storage.save_research
        save(summary, store.root / storage.RESULTS)
        digest = fingerprint([key, traces])
        try:
            store.put("charts", key, {"traces": traces, "digest": digest})
        except Conflict:
            if store.get("charts", key)["digest"] != digest:
                raise Conflict("已有同编号实验的曲线不一致")
    return {"id": key, "saved": req.save, "summary": summary, "traces": traces}


def register(app, store):
    @app.get("/api/validation/plan")
    def plan():
        return plan_template()

    @app.post("/api/validation")
    def run(body: Experiment):
        return experiment(store, body)

    @app.get("/api/validation/{key}")
    def charts(key: str):
        row = store.find("charts", key)
        if not row:
            return {"traces": []}
        visible_record(store, key)
        if fingerprint([key, row["traces"]]) != row["digest"]:
            raise ValueError("曲线记录不一致")
        return {"traces": row["traces"]}
