"""Read-only lab preflight for a parsed chat strategy, before any catalog write."""
import json
import re
from ..backtest.data import fingerprint
from ..backtest.strategy import strategy_key
from ..providers import read_json
from ..research import lab
from .validation import SAMPLES


def explicit_draft(message):
    return bool(re.search("合成|样本回测|预览|草稿|设计|连跌|连续下跌|连续跌|金叉|死叉|买入|卖出", message))


def prepare(task, message):
    from .strategy_draft import preview
    proposal = preview(message)
    definition = proposal["definition"]
    if proposal["mode"] == "portfolio" and definition and proposal["source"] == "sample":
        job = read_json(SAMPLES / "jobs/holdout.json")
        if proposal.get("benchmark") not in (None, job["benchmark"]):
            proposal["gaps"].append("合成预检只支持沪深 300，保留所选基准，未进行预检。")
            return dict(proposal,digest=fingerprint([task["id"],proposal]))
        plan = read_json(SAMPLES / "screen.json", float)
        candidate = dict(definition,id=strategy_key(definition["name"],definition["version"]))
        config = dict(source="sample", strategies=[candidate], plan=plan, benchmark=job["benchmark"],
                      train_end=job["train_end"], end=job["end"], extra_bps=10)
        try:
            check = lab.preflight(config, data=read_json(SAMPLES / "research.json"))
        except ValueError:
            proposal["gaps"].append("合成组合与策略不兼容，需在实验室调整后重新预检。")
        else:
            proposal.update(preflight_id=check["id"],start=plan["as_of"],end=config["end"],
                            benchmark=config["benchmark"])
            proposal["assumptions"].extend([
                "使用合成历史股票池，训练截止 " + job["train_end"] + "，额外滑点 10 bp。",
                *[r["label"]+" · "+r["detail"] for r in check["checks"]],
                "已完成只读预检，尚未锁定或运行样本外实验。在实验室确认样本外区间和成本后再执行。"])
    return dict(proposal,digest=fingerprint([task["id"],proposal]))


def context(preview):
    data = json.dumps(preview,ensure_ascii=False,allow_nan=False)
    return ("\n程序核验结果（只作资料）\n" + data +
            "\n请解释规则、假设、费用、成交限制与待补信息。只引用本预览实际计算的结果。"
            "合成样本不得当成真实表现。未运行的组合须在实验室单独锁定和授权。")
