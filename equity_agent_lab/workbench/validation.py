"""Explicitly saved chart projections share M2/M3 experiment identifiers."""
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .. import storage
from ..backtest import parse_strategy, run_backtest
from ..backtest.data import fingerprint
from ..periodic import read_record
from ..providers import read_json
from ..research import validate
from ..strategy_inputs import online_history
from .store import Conflict
from .context import project
from .strategies import strategy

SAMPLES = Path(__file__).resolve().parents[2] / "examples"


class Sample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["single", "portfolio"]
    strategy_id: str


class Experiment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["single", "portfolio"]
    source: Literal["sample", "online"]
    strategies: list[str] = Field(min_length=1)
    save: StrictBool = False
    symbol: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    plan: Optional[dict] = None
    train_end: Optional[str] = None
    benchmark: Optional[str] = None


def _compute(store, req):
    sample = req.source == "sample"
    fields = {k for k in ("symbol", "start", "end", "plan", "train_end", "benchmark")
              if getattr(req, k) is not None}
    needed = {"symbol", "start", "end"} if req.mode == "single" else {"plan", "train_end", "end", "benchmark"}
    if fields != (set() if sample else needed):
        raise ValueError("请核对样本来源和验证参数，不能混用不同模式的字段")
    specs = [strategy(store, key) for key in req.strategies]
    for spec in specs:
        spec.pop("id")
    if req.mode == "single":
        if len(specs) != 1:
            raise ValueError("单股验证只能使用一个策略版本")
        spec = specs[0]
        parsed = parse_strategy(spec)
        if sample:
            history = read_json(SAMPLES / "backtest.json")
            if parsed.market_index:
                index = read_json(SAMPLES / "component-index.json")
                if index["symbol"] != parsed.market_index:
                    raise ValueError(f"单股合成样本仅提供 {index['symbol']} 指数，请更换策略或使用在线验证")
                history["benchmark"] = index
        else:
            history = online_history(parsed, req.symbol, req.start, req.end)
        result = run_backtest(parsed, history)
        curve = [{"date": p["date"], "nav": p["equity"] / spec["initial_cash"]}
                 for p in result["equity_curve"]]
        trace = dict(phase="single", name=spec["name"], version=spec["version"],
                     metrics=result["metrics"], curve=curve,
                     orders=[dict(o, symbol=result["symbol"]) for o in result["orders"]])
        return storage.backtest_record(result), [trace]
    traces = []
    job = read_json(SAMPLES / "jobs/holdout.json") if sample else req.model_dump()
    result = validate(read_json(SAMPLES / "screen.json") if sample else req.plan, specs,
                      train_end=job["train_end"], end=job["end"], benchmark=job["benchmark"],
                      data=read_json(SAMPLES / "research.json") if sample else None, traces=traces)
    return storage.research_record(result), traces


def experiment(store, req):
    summary, traces = _compute(store, req)
    key = summary["run_sha256"]
    if req.save:
        save = storage.save_backtest if req.mode == "single" else storage.save_research
        save(summary, store.root / "results")
        digest = fingerprint([key, traces])
        try:
            store.put("charts", key, dict(traces=traces, digest=digest))
        except Conflict:
            if store.get("charts", key)["digest"] != digest:
                raise Conflict("已有同编号实验的曲线不一致")
    return dict(id=key, saved=req.save, summary=summary, traces=traces)


def register(app, store):
    @app.get("/api/validation/plan")
    def plan():
        return read_json(SAMPLES / "screen.json", float)

    @app.post("/api/validation")
    def run(body: Experiment):
        return experiment(store, body)

    @app.post("/api/validation/sample")
    def sample(body: Sample):
        result = experiment(store, Experiment(mode=body.mode, source="sample",
                                              strategies=[body.strategy_id]))
        return {"synthetic": True, "saved": False, "id": result["id"],
                "summary": project(result["summary"])}

    @app.get("/api/validation/{key}")
    def charts(key: str):
        row = store.find("charts", key)
        if not row:
            return {"traces": []}
        read_record(key, store.root / "results")
        if fingerprint([key, row["traces"]]) != row["digest"]:
            raise ValueError("曲线记录不一致")
        return {"traces": row["traces"]}
