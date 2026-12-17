"""Server-side task planning and durable progress. No chat text in task records."""
import hashlib
import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from .drafts import INSTRUCTIONS, resolve_codes


class Preview(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: str = Field(min_length=1, max_length=16000)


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
def plan(message):
    if re.search(r"(?:只|仅)[^。！？\n]{0,25}(?:报价|行情|快照|现价|最新价|股价|多少钱)", message):
        kind = "quote"
    elif re.search(r"跟踪|追踪|每[日周月]|定时|监控|提醒", message):
        kind = "tracking"
    elif re.search(r"回测|均线|金叉|死叉|策略|样本外|选股|连跌|连续下跌|连续跌|日线上穿|日线下穿", message):
        kind = "strategy"
    elif re.search(r"分析|研究报告|研报|深度研究|研究一下|公司研究|研究草稿", message):
        kind = "company"
    elif re.search(r"报价|行情|快照|现价|股价|多少钱|最新价", message):
        kind = "quote"
    else:
        kind = "question"
    label, scope, steps = PLANS[kind]
    return dict(kind=kind, label=label, scope=scope, steps=steps, model_limit=12, tool_limit=24)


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
        self.evidence = False
        self.record = store.put("turns", token, dict(digest=digest, task=self.data))

    def update(self, *, status=None, tool=False, model=False, symbol=None):
        data = self.data
        if tool or model:
            key = "tool" if tool else "model"
            if data[key+"_calls"] >= data[key+"_limit"]:
                raise ValueError("本轮任务已达到预算上限")
            data[key+"_calls"] += 1
        if symbol and re.fullmatch(r"\d{6}\.(SH|SZ)", symbol) and not data["symbol"] and not data["ambiguous"]:
            data["symbol"] = symbol
        if status:
            data["status"] = status
        if symbol:
            self.evidence = True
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
                "strategy":"先核对可用参数，再预览实验，未运行时明确标为未回测。",
                "tracking":"仅提供跟踪建议，未授权不可创建或启用任务。",
                "quote":"本次仅查行情快照并核对来源、时间。不要获取其他资料。"}.get(kind)


def latest(chat, session_id):
    chat.store.get("sessions",session_id)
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
        return plan(body.message)

    @app.post("/api/tasks/strategy-preview")
    def offline_strategy(body: Preview):
        from .experiments import prepare
        return prepare({"id":task_id(body.message)},body.message)

    @app.get("/api/sessions/{key}/task")
    async def inspect(key: Key):
        return {"task":latest(chat,key)}
