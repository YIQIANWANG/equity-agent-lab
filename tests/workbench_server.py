"""For local browser tests only. The factory requires an isolated empty directory."""
import asyncio
import json
from datetime import date
import tempfile
from pathlib import Path
from unittest.mock import patch

import uvicorn
from paper_fixture import paper_fixture
from job_fixture import sample_screen
from review_fixture import review_reply

from equity_agent_lab.workbench.app import create_app
from equity_agent_lab.periodic import run_job


async def fixture_run(message, resume, emit, approve):
    emit("session", "offline-test")
    emit("usage", dict(input_tokens=100, output_tokens=50, cost_usd=None))
    if message.startswith("投研评审：首页解读"):
        assert resume is None
        emit("delta", json.dumps({"insights": [
            {"ref": "S1", "insight": "首条材料需要复核", "question": "还需要哪些原件？"}]}))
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
    if message.startswith("数据核对"):
        emit("delta", f"\n[早于证据]({report})")
        for tool in ("strategies", "records", "sample", "replay"):
            emit("tool", "mcp__equity-lab__" + tool)
        emit("tool", "已加载 · investing-market-data")
        news = "https://finance.eastmoney.com/a/fixture.html"
        unsafe = ["https://www.cninfo.com.cn.invalid/report", "http://www.cninfo.com.cn/report",
                  "https://user@stock.eastmoney.com/report", "javascript:fixture"]
        emit("evidence", dict(symbol="600001.SH", links=[report, news, *unsafe], rows=[
            dict(label="行情快照", state="ok", text="已取得"),
            dict(label="日线走势", state="partial", text="需复核"),
            dict(label="财务数据", state="ok", text="已取得"),
            dict(label="估值", state="partial", text="需复核"),
            dict(label="公司公告", state="ok", text="已取得"),
            dict(label="新闻线索", state="unavailable", text="未取得")]))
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
        emit("tool", "replay")
        emit("delta", "模拟净值存在波动。" if "初稿" in message else "组合收益包含现金分红假设。")
        return
    if "停止" in message:
        await asyncio.sleep(30)
    emit("tool", "replay")
    allowed = await approve("replay")
    emit("delta", "已允许复算" if allowed else "已拒绝复算")


def sample_quote(code):
    return dict(kind="quote", symbol=code, source="synthetic", fetched_at="2025-01-17T15:32:00+08:00",
                freshness="last_session", warnings=["合成快照，未请求公网"],
                data=dict(quote_time="2025-01-17T15:00:00+08:00", price=10.8,
                          change_pct=1.2, volume_lots=1000, high=11, low=10))


def scheduled_screen(*args):
    if not getattr(scheduled_screen, "attempted", False):
        scheduled_screen.attempted = True
        raise ValueError("模拟首次上游失败")
    return sample_screen(*args)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root, paper_fixture(), \
            patch("equity_agent_lab.periodic.runner.latest_close", return_value=date(2025, 1, 9)), \
            patch("equity_agent_lab.workbench.screening.compute", side_effect=scheduled_screen), \
            patch("equity_agent_lab.market.get_quote", side_effect=sample_quote), \
            patch("equity_agent_lab.workbench.stock_research._quote", return_value={"status": "partial"}):
        models = Path(root) / "data"
        models.mkdir(exist_ok=True)
        (models / "desktop-gpt.json").write_text(json.dumps(
            dict(id="gpt-fixture", contextWindow=8192, maxTokens=512)))
        (models / "models.json").write_text(json.dumps([
            dict(provider="lab", model="offline", input_rate=1, output_rate=2)]))
        run_job(Path("examples/jobs/holdout.json"), directory=Path(root) / "results")
        uvicorn.run(create_app(root, fixture_run, bridge=True), host="127.0.0.1", port=18765,
                    proxy_headers=False, access_log=False)
