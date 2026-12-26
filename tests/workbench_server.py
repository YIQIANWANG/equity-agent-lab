"""For local browser tests only. The factory requires an isolated empty directory."""
import asyncio
import json
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import uvicorn
from job_fixture import sample_screen
from minute_fixture import sample
from paper_fixture import paper_fixture
from review_fixture import review_reply
from validation_fixture import portfolio, validation_fixture

from equity_agent_lab.market import SHANGHAI
from equity_agent_lab.workbench import minute_feed, minute_paper, validation
from equity_agent_lab.workbench.app import create_app
from equity_agent_lab.workbench.strategies import strategies


async def fixture_run(message, resume, emit, approve):
    emit("session", "offline-test")
    counts = {"input_tokens": 100, "output_tokens": 50, "uncached_input_tokens": 10,
              "cache_read_tokens": 70, "cache_write_tokens": 20}
    emit("usage", dict(**counts, cost_usd=None, attempts=[dict(**counts, step=1, retry=0, status="done")]))
    if message.startswith("投研评审：研究对话任务分派"):
        plan = json.loads(message.splitlines()[-1])
        team = [plan["preferred"] or plan["default"]]
        if "协作验证" in plan["question"]:
            team = ["financial-analysis", "risk-review"]
        emit("delta", json.dumps({"agents": team}))
        return
    message = message.partition("\n会话摘录")[0]
    if "协作验证" in message:
        emit("delta", "协作结论已核对" if emit.agent_id == "financial-analysis" else "独立核对风险")
        return
    if message.startswith("投研评审：报告五方/"):
        material = json.loads(message.splitlines()[-1])
        opinion = {"opinion": "核实销量变化", "quote": material["excerpt"][:4]}
        if message.splitlines()[0].endswith("risk"):
            due = date.fromisoformat(material["start"]) + timedelta(days=6)
            opinion.update(hypothesis="上穿均线后维持强势", support=["需求增加"],
                           opposition=["库存压力"], invalid_if="收盘跌回均线下方",
                           rule={"kind": "ma", "direction": "up", "period": 20,
                                 "trigger_by": due.isoformat(), "horizon": 5})
        emit("delta", json.dumps(opinion))
        return
    if message.startswith("投研评审：文档整理"):
        emit("delta", json.dumps({"summary": "关注测试行业需求。", "body": (
             "## 行业需求\n\n行业需求上升。需要留意**库存**。\n\n"
             "| 观察项 | 状态 |\n| --- | --- |\n| 需求 | 上升 |\n\n"
             "![示意](https://example.org/image.png) [不可点击](javascript:alert)\n"),
             "edges": [{"from_name": "需求", "to_name": "销量", "relation": "影响", "evidence": "需求影响销量", "inferred": True}]}))
        return
    if message.startswith("投研评审：个股简评"):
        emit("delta", "样本指标变化，待进一步验证。")
        return
    if message.startswith("投研评审："):
        assert resume is None
        await asyncio.sleep(.1)
        emit("delta", review_reply(message.splitlines()[0].split("：")[1]))
        return
    if message.startswith("不要调用工具。请仅回复 EAL_"):
        emit("delta", message.split("仅回复 ")[1])
        return
    emit("delta", "正在核对样本")
    await asyncio.sleep(.2)
    report = "https://static.cninfo.com.cn/fixture/report.pdf"
    if message.startswith(("预览策略", "回测连续下跌")):
        emit("delta", "请核对策略草稿，尚未执行回测。")
        return
    if message.startswith("帮我分析合成公司 600001"):
        emit("evidence", {"symbol": "600001.SH", "rows": [{"label": "公告原件", "state": "ok", "text": "已取得"}],
             "facts": [{"kind": "originals","text": "合成公告已定位第 1 页","source": "合成公告第 1 页",
                        "date": "2025-01-15","url": None,"state": "ok"},
                    {"kind": "financials","text": "合成样本盈利改善","source": "合成财务摘要",
                     "date": "2025-01-16","url": None,"state": "ok"},
                    {"kind": "financials","text": "合成样本现金流下降","source": "合成对照",
                     "date": "2025-01-16","url": None,"state": "ok"},
                    {"kind": "news","text": "合成新闻线索","source": "待核实",
                     "date": "2025-01-16","url": None,"state": "partial"}]})
        emit("delta", "研究论点：合成公司盈利改善\n支持依据：合成财报显示利润上升\n"
             "反方证据：现金流尚未同向改善\n失效条件：连续两期利润下滑\n"
             "产业链：材料 | 生产 | 价格传导 | 成本待核")
        return
    if message.startswith("数据核对"):
        emit("delta", f"\n[早于证据]({report})")
        for tool in ("strategies", "records"):
            emit("tool", "mcp__equity-lab__" + tool)
        emit("tool", "已加载 · investing-market-data")
        news = "https://finance.eastmoney.com/a/fixture.html"
        unsafe = ["https://www.cninfo.com.cn.invalid/report", "http://www.cninfo.com.cn/report",
                  "https://user@stock.eastmoney.com/report", "javascript:fixture"]
        filing = "https://static.cninfo.com.cn/finalpage/2025-01-15/100001.pdf"
        correction = "https://static.cninfo.com.cn/finalpage/2025-01-17/100002.pdf"
        originals = [
            {"title": "合成公司年度报告", "date": "2025-01-15", "url": filing, "pages": [2, 7],
             "state": "verified", "sha256": "a" * 64, "correction": False},
            {"title": "合成公司年度报告更正", "date": "2025-01-17", "url": correction, "pages": [],
             "state": "conflict", "sha256": None, "correction": True},
            {"title": "合成公司公告索引", "date": "2025-01-16", "url": filing.replace("100001", "100003"),
             "pages": [], "state": "index_only", "sha256": None, "correction": False},
            {"title": "外站链接不作原件", "date": "2025-01-16", "url": news, "pages": [1],
             "state": "verified", "sha256": "b" * 64, "correction": False},
        ]
        emit("evidence", {"symbol": "600001.SH", "links": [report, news, filing, correction, *unsafe],
                          "originals": originals, "rows": [
            {"label": "行情快照", "state": "ok", "text": "已取得"},
            {"label": "日线走势", "state": "partial", "text": "需复核"},
            {"label": "财务数据", "state": "ok", "text": "已取得"},
            {"label": "估值", "state": "partial", "text": "需复核"},
            {"label": "公司公告", "state": "ok", "text": "已取得"},
            {"label": "新闻线索", "state": "unavailable", "text": "未取得"}]})
        emit("delta", "### 财务摘要\n|期间|营业总收入|归母净利|加权 ROE|\n"
             "|---|---:|---:|---:|\n|样例期|1111.52|120.31|7.58%|\n\n**已核对")
        emit("delta", f"合成数据**\n[年报]({report}) · **[新闻]({news})**\n"
                      f"[未核实]({report}?extra) ![图片]({report}) <img src=\"{report}\">\n"
                      + " ".join(f"[不可点击]({url})" for url in unsafe))
        return
    if message.startswith("跨轮引用"):
        emit("delta", f"[其他轮次]({report})\n\n|指标|数值|\n|---|---|\n|样本数量|79|\n")
        return
    if "仅根据关联选股记录" in message:
        emit("delta", "已复核合成候选名单")
        return
    if message.startswith("报告样例"):
        emit("tool", "records")
        emit("delta", "模拟净值存在波动。" if "初稿" in message else "组合收益包含现金分红假设。")
        return
    if "停止" in message:
        await asyncio.sleep(30)
    emit("tool", "records")
    allowed = await approve("records")
    emit("delta", "已允许复算" if allowed else "已拒绝复算")


def sample_quote(code):
    return {"kind": "quote", "symbol": code, "source": "tencent",
            "reference_at": "2025-01-17T15:00:00+08:00", "fetched_at": "2025-01-17T15:32:00+08:00",
            "freshness": "last_session", "warnings": [],
            "data": {"quote_time": "2025-01-17T15:00:00+08:00", "price": 10.8,
                     "change_pct": 1.2, "volume_lots": 1000, "high": 11, "low": 10}}


def scheduled_screen(*args):
    if not getattr(scheduled_screen, "attempted", False):
        scheduled_screen.attempted = True
        raise ValueError("模拟首次上游失败")
    return sample_screen(*args)


def sample_minutes(symbols, days, intervals, now):
    batches, _ = sample(symbols, intervals)
    return ({i: [f for f in frames if date.fromisoformat(f["time"][:10]) in days
                 and datetime.fromisoformat(f["time"]) <= now] for i, frames in batches.items()}, [])


if __name__ == "__main__":
    create_portfolio = minute_paper.create
    opening = datetime(2025, 1, 6, 9, 0, tzinfo=SHANGHAI)
    settlement = datetime(2025, 1, 8, 16, 0, tzinfo=SHANGHAI)
    with tempfile.TemporaryDirectory() as root, paper_fixture(), validation_fixture(), \
            patch.object(validation, "plan_template", side_effect=lambda: portfolio()["plan"]), \
            patch.object(minute_paper, "create", side_effect=lambda db, body, now: create_portfolio(db, body, opening)), \
            patch.object(minute_feed, "load", side_effect=sample_minutes), \
            patch("equity_agent_lab.workbench.minute_service.clock", return_value=settlement), \
            patch("equity_agent_lab.periodic.runner.latest_close", return_value=date(2025, 1, 9)), \
            patch("equity_agent_lab.workbench.screening.compute", side_effect=scheduled_screen), \
            patch("equity_agent_lab.workbench.watch.snapshot", return_value={
                "as_of": "2025-01-17", "values": [{"label": "样本指标", "value": "12"}],
                "warnings": [], "source": "eastmoney"}), \
            patch("equity_agent_lab.market.get_quote", side_effect=sample_quote), \
            patch("equity_agent_lab.workbench.stock_research._quote", return_value={"status": "partial"}):
        models = Path(root) / "data"
        models.mkdir(exist_ok=True)
        (models / "desktop-gpt.json").write_text(json.dumps(
            {"id": "gpt-fixture", "contextWindow": 8192, "maxTokens": 512}))
        (models / "models.json").write_text(json.dumps([
            {"provider": "lab", "model": "offline", "input_rate": 1, "output_rate": 2}]))
        app = create_app(root, fixture_run, bridge=True)
        store = app.state.store
        validation.experiment(store, validation.Experiment(**portfolio(), save=True,
                              strategies=[s["id"] for s in strategies(store)]))
        uvicorn.run(app, host="127.0.0.1", port=18765,
                    proxy_headers=False, access_log=False)
