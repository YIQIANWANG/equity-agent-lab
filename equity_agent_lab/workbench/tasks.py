"""Server-side task planning and durable progress. No chat text in task records."""
from __future__ import annotations

import hashlib
import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from . import dispatch
from .drafts import INSTRUCTIONS, resolve_codes


class Preview(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: str = Field(min_length=1, max_length=16000)
    preferred_agent: str | None = Field(default=None, min_length=1, max_length=48)


Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]
PLANS = {
    "quote": ("行情快照", ["证券匹配", "行情快照"], ["核对标的", "查询快照", "核对时点"]),
    "company": ("公司研究草稿", ["行情", "历史", "财务", "公告", "估值"],
                ["核对标的", "收集证据", "组织论点", "等待审核"]),
    "strategy": ("策略验证", ["策略规则", "历史价格", "基准", "交易成本"],
                 ["提取规则", "核对数据", "检查可执行性", "预览实验"]),
    "tracking": ("跟踪方案", ["已确认论点", "追踪条件", "复核日期"],
                 ["核对依据", "整理条件", "等待单独授权"]),
    "question": ("只读问答", ["按问题选用资料"], ["理解问题", "按需核实", "回答"]),
}


def _quote_request(message):
    no_analysis = r"(?:请)?(?:不要|不用|无需|不必|别|勿)(?:做)?(?:任何)?(?:分析|解读|展开)"
    request = re.sub(r"^" + no_analysis + r"[，,。 ]*", "", message)
    return re.sub(r"[，,。 ]*" + no_analysis + r"[。！ ]*$", "", request)


def _quote_subject(message, name=""):
    # All text other than the exact name must be just the request wording.
    # A short name cannot match a prefix or suffix of a different stock.
    request = _quote_request(message).casefold()
    if name:
        before, found, after = request.partition(name.casefold())
        if not found:
            return False
        request = before + " " + after
    return not re.sub(
        r"请问|请|帮我|帮忙|那|只|查询|查|看|再|一下|它|该股|这只股票|这只股|这家公司|该公司|的|今天|"
        r"现在|当前|实时|最新价|最新|今日|股票|报价|行情|快照|现价|股价|多少钱|多少|是|为|呢|吗|[？?。！、\s]",
        "", request)


def _snapshot(message):
    # Only a standalone quote request may bypass semantic routing and restrict MCP.
    # In particular, “这只股票” is not a restriction and a historical quote needs bars.
    request = _quote_request(message)
    if not re.search(r"(?:报价|行情|快照|现价|最新价|股价|多少钱)\s*"
                     r"(?:(?:是|为)?多少(?:钱)?|[沪深]?(?:sh|sz)?\d{6}(?:\.(?:sh|sz))?)?[呢吗]?[?？。！ ]*$",
                     request, re.IGNORECASE):
        return False
    historical_or_compound = re.search(
        r"历史|过去|最近|去年|昨日|昨天|上周|上月|上个|未来|预测|走势|趋势|日线|分钟|近.{0,4}[天周月年]|复权"
        r"|前天|前日|前一|上一|此前|当时|之前|明天|明日|[日天周月年]前|[年月周][初末底]|小时[前后]"
        r"|\d{1,2}[:：./-]\d{1,2}|(?:19|20)\d{6}"
        r"|[0-9零一二三四五六七八九十几两]\s*(?:[年月点]|日(?!内)|个?交易日)"
        r"|不要?只|不仅|除了|别只|和|以及|同时|再|对比|比较|分析|研究|解释|原因|为什么"
        r"|公告|新闻|基本面|技术面|回测|预览|策略|提醒|跟踪|监控|定时|[,，、；;\n]", request,
    )
    return not (historical_or_compound or dispatch.specialist_request(request))


def plan(message):
    if dispatch.text_only(message):
        return {"kind": "question", "label": "只读问答", "scope": ["不调用工具"], "steps": PLANS["question"][2],
                "model_limit": 12, "tool_limit": 0}
    if _snapshot(message):
        kind = "quote"
    elif dispatch.material_summary(message):
        kind = "question"
    elif re.search(r"跟踪|追踪|定时|监控|提醒", message):
        kind = "tracking"
    elif re.search(r"回测|均线|金叉|死叉|策略|样本外|选股|连跌|连续下跌|连续跌|日线上穿|日线下穿", message):
        kind = "strategy"
    elif re.search(r"每[日周月]", message):
        kind = "tracking"
    elif (re.search(r"分析|研究报告|研报|深度研究|研究一下|公司研究|研究草稿", message)
          and resolve_codes(message) is not None
          and not re.search(r"比较|对比|多只|两只|多家|分别|同行|行业|产业链|板块|两家|竞品", message)
          and (not dispatch.specialist_request(message)
               or re.search(r"综合分析|全面分析|深度研究|公司研究|研究草稿|基本面|经营情况|经营变化", message))):
        kind = "company"
    else:
        kind = "question"
    label, scope, steps = PLANS[kind]
    return {"kind": kind, "label": label, "scope": scope, "steps": steps, "model_limit": 12, "tool_limit": 24}


def task_id(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Task:
    def __init__(self, store, token, digest, message):
        self.store = store
        self.token = token
        codes = resolve_codes(message)
        self.data = dict(plan(message), id=task_id(token), status="running", progress=[], step=1,
                         model_calls=0, tool_calls=0, symbol=next(iter(codes or []), None),
                         ambiguous=codes is None)
        if self.data["kind"] == "quote" and codes == set() and _quote_subject(message):
            # A follow-up may refer to the last completed turn, never a different named stock.
            previous = (store.latest_turn(token.partition("/")[0]) or {}).get("task") or {}
            if (previous.get("status") == "done" and not previous.get("ambiguous")
                    and previous.get("step") == len(previous.get("steps", []))):
                self.data["symbol"] = previous.get("symbol")
        self.evidence = False
        self.record = store.put("turns", token, {"digest": digest, "task": self.data})

    def observe(self, message, receipt):
        if not any(r.get("state") in ("ok", "partial") for r in receipt["rows"]):
            return
        if self.data["kind"] == "quote":
            # Only a scope-checked, dated snapshot can bind a stock by name.
            if "quote_names" not in receipt or self.data["ambiguous"]:
                return
            if not self.data["symbol"] and not any(
                    _quote_subject(message, name) for name in receipt["quote_names"]):
                return
        self.update(symbol=receipt["symbol"])

    def update(self, *, status=None, tool=False, model=False, symbol=None):
        data = self.data
        if tool or model:
            key = "tool" if tool else "model"
            if data[key+"_calls"] >= data[key+"_limit"]:
                raise ValueError("本轮任务已达到预算上限")
            data[key+"_calls"] += 1
        if symbol and not data["ambiguous"] and re.fullmatch(r"\d{6}\.(SH|SZ)", symbol):
            if not data["symbol"]:
                data["symbol"] = symbol
            if symbol == data["symbol"]:
                self.evidence = True
        if status:
            data["status"] = status
        if status == "done" and (self.evidence or data["kind"] == "question"):
            data["step"] = len(data["steps"])
        elif model or tool or symbol:
            data["step"] = max(data["step"], min(len(data["steps"])-1, 2 + int(self.evidence)))
        progress = data["progress"]
        label = {"done":"对话完成", "error":"执行失败", "cancelled":"已取消"}.get(
            status, "收到证据摘要" if symbol else "调用工具" if tool else "模型推理")
        if status == "done" and data["step"] < len(data["steps"]):
            label = "未取得完整证据，需补充核对"
        if not progress or progress[-1] != label:
            progress.append(label)
        self.record = self.store.put("turns",self.token,dict(self.record, task=data),self.record["rev"])

    def instruction(self):
        kind = self.data["kind"]
        return {"company":INSTRUCTIONS,
                "strategy":"只用真实历史行情。先核对标的、日期和策略版本，缺少参数时请用户补充。未运行时明确标为未回测。",
                "tracking":"仅提供跟踪建议，未授权不可创建或启用任务。",
                "quote":"本次仅查行情快照并核对来源、时间。不要获取其他资料。"}.get(kind)


def latest(chat, session_id):
    chat.require_session(session_id)
    row = chat.store.latest_turn(session_id)
    if row and row.get("task"):
        data = row["task"].copy()
        if data["status"] == "running":
            stream = chat.streams.get(session_id)
            if not stream or stream.active != row["id"].split("/",1)[1]:
                data["status"] = "interrupted"
        from .archive import materials
        return materials(chat,data)


def register(app, chat):
    @app.post("/api/tasks/preview")
    def preview(body: Preview):
        proposal = plan(body.message)
        labels = dispatch.roster()
        names = dispatch.estimate(body.message, proposal["kind"], labels, body.preferred_agent)
        return dict(proposal, dispatch=dispatch.describe(names, labels))

    @app.post("/api/tasks/strategy-preview")
    def offline_strategy(body: Preview):
        from .experiments import prepare
        return prepare({"id":task_id(body.message)},body.message)

    @app.get("/api/sessions/{key}/task")
    async def inspect(key: Key):
        return {"task":latest(chat,key)}
