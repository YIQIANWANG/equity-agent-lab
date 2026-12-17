"""Opt-in integration: public equity data, real DSH/MCP, local deterministic model, isolated DB."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from uuid import uuid4
import time
from unittest.mock import patch

from fastapi.testclient import TestClient
from verify_dsh import ADAPTER, ROOT, PATH

from equity_agent_lab.workbench import runtime
from equity_agent_lab.workbench.app import create_app

SYMBOL = "600519.SH"
ANSWER = ("研究论点：合成评测，核对披露后再判断经营趋势。\n支持依据：请检查本轮原件定位。\n"
          "反方证据：缺少独立交叉核验。\n失效条件：披露被更正或来源不一致。")


def configure(root):
    for name in (".agents/skills","agents","integrations/dsh"):
        shutil.copytree(ROOT / name,root / name)
    (root / ".venv").symlink_to(ROOT / ".venv",target_is_directory=True)
    (root / "data").mkdir()
    (root / "data/models.json").write_text(json.dumps([dict(provider="eal-offline-fixture",model="research")]))
    # Use the normal stdio server and argument validation. Route only read-only
    # stock calls to this temporary checkout; never contact a running workbench.
    bridge = root / "equity_agent_lab/workbench"
    bridge.mkdir(parents=True)
    for package in (bridge.parent,bridge):
        (package / "__init__.py").touch()
    (bridge / "mcp.py").write_text(f"""
import json, sys
from pathlib import Path
sys.path.insert(0,{str(ROOT)!r})
for key in list(sys.modules):
    if key.startswith('equity_agent_lab'):
        del sys.modules[key]
from equity_agent_lab.workbench import mcp
from equity_agent_lab.workbench.stock_research import Research, research
def read(spec,args):
    if spec != mcp.TOOLS['stock_research'] or args['symbol'] != '600519.SH':
        raise ValueError
    return research(Research(**args))
mcp.call = read
for line in sys.stdin:
    reply=mcp.dispatch(json.loads(line))
    if reply:print(json.dumps(reply),flush=True)
""")
    requests = [["skill",dict(name="stock-analysis")],["skill",dict(name="investing-market-data")],
                ["mcp__equity-lab__stock_research",dict(scope="brief",symbol=SYMBOL)],
                ["mcp__equity-lab__stock_research",dict(scope="originals",symbol=SYMBOL,
                                                       start="2025-04-01",end="2025-04-28")]]
    adapter = root / "fixture.mjs"
    adapter.write_text("const ROLES={}, REQUESTS="+json.dumps(requests)+";\n"+
                       ADAPTER.replace('"离线固定回复。"',json.dumps(ANSWER)))
    patchfile = root / "fixture.yml"
    rows = [dict(id=key,disabled=True) for key in (
        "llm-deepseek", "llm-deepseek-account","llm-pi-ai","web-search-deepseek","web-deepseek-api",
        "web-fetch-http","session-title-llm")]
    rows.append({"insert":[dict(id="fixture",name=adapter.as_uri(),inject=["llm"])]})
    patchfile.write_text(json.dumps(rows))
    return patchfile


def verify(root):
    fixture = configure(root)
    original = runtime._launch
    def launch(*args,**kwargs):
        cmd,env,params=original(*args,**kwargs)
        return cmd+["--patch",str(fixture)],env,params

    env=dict(HOME=str(root),PATH=PATH,TMPDIR=str(root))
    with patch.dict(os.environ,env,clear=True),patch.object(runtime,"ROOT",root),\
            patch.object(runtime,"_launch",launch):
        app=create_app(root,bridge=False)
        chat=app.state.chat
        model=next(iter(chat.catalog.routes))
        with TestClient(app,base_url="http://127.0.0.1") as api:
            api.headers["X-Lab-Token"]=api.get("/api/bootstrap").json()["token"]
            def post(path,**payload):
                response=api.post("/api/"+path,json=payload)
                if not response.is_success:
                    raise RuntimeError("请求失败 "+path.split("/")[-1]+" "+str(response.status_code))
                return response.json()
            path="sessions/"+post("sessions",title="隔离流程验收",model_id=model)["id"]+"/"
            post(path+"turns",message="帮我分析贵州茅台（600519.SH），检查公告原件。",request_id="study")
            stream=api.get("/api/"+path+"events").text.splitlines()
            if not stream or json.loads(stream[-1])["type"]!="done":
                raise RuntimeError("DSH 研究轮次未完成")
            task=api.get("/api/"+path+"task").json()["task"]
            draft=task["draft"]
            assert draft["symbol"]==SYMBOL
            kinds=sorted({fact["kind"] for fact in draft["facts"]})
            print("收到可追溯卡片",kinds,flush=True)
            assert "originals" in kinds and "financials" in kinds
            evidence=[dict(index=i,side="context") for i,f in enumerate(draft["facts"])
                      if f["state"]=="ok"][:12]
            assert len(evidence)>=2, "可核对证据不足，不能验证多项传递"
            shared=dict(task_id=task["id"],epoch=1)
            selection=dict(shared,digest=draft["digest"],selected=["report","thesis","event","pool"],
                           evidence=evidence)
            approval=post(path+"archive/preview",**selection)["approval"]
            assert not chat.store.all("reports")
            saved=post(path+"archive/confirm",**selection,authorized=True,approval=approval)["saved"]
            assert len(saved)==4
            # No real model is invoked. This fixture tests review integrity, not financial reasoning.
            async def opinion(message,resume,emit,approve):
                role=message.splitlines()[0].split("：")[1]
                if role=="risk":
                    reply=dict(summary="仅测试评审关联，仍需独立证据。",conflicts=[],questions=["原件是否更新？"])
                elif role=="首页解读":
                    reply=dict(insights=[dict(ref="S1",insight="样例关联已核对",question="需补充哪些证据？")])
                else:
                    reply=dict(stance="uncertain",reason="原件定位尚需交叉核实",refs=["E1"],gap="待补独立资料")
                emit("delta",json.dumps(reply,ensure_ascii=False))
            chat.run=opinion
            query=dict(shared,model_id=model)
            review=post(path+"review/preview",**query)
            expected=[draft["facts"][r["index"]] for r in evidence]
            assert [(v["text"],v["source"],v["date"]) for v in review["material"]["evidence"]] == [
                (v["text"],v["source"],v["date"]) for v in expected]
            print("多项材料逐条一致", len(expected), flush=True)
            key=post(path+"review/start",**query,request_id="live-fixture",authorized=True,
                     approval=review["approval"])["id"]
            for _ in range(100):
                panel=api.get("/api/reviews/"+key).json()
                if panel["status"]!="running":break
                time.sleep(.02)
            assert panel["status"]=="ready" and panel["progress"]==5
            post("reviews/"+key+"/confirm",digest=panel["digest"],decision="defer",
                 note="隔离验收，暂缓判断",authorized=True)
            strategy=api.get("/api/strategies").json()[0]["id"]
            for action in ("watch","paper","job"):
                options=dict(shared,action=action)
                if action=="paper":options["strategy_id"]=strategy
                preview=post(path+"followup/preview",**options)
                assert not preview["due"]
                post(path+"followup/confirm",**options,authorized=True,approval=preview["approval"])
            assert not chat.store.all("jobs")[0]["enabled"] and not chat.store.all("runs")
            assert chat.store.all("paper")[0]["as_of"] is None
            dashboard=api.get("/api/dashboard").json()
            assert dashboard["changes"] and not dashboard["due"]
            result=post("dashboard/interpret",digest=dashboard["brief"]["digest"],model_id=model,
                        request_id=str(uuid4()),authorized=True)
            assert result["insights"][0]["ref"]=="S1"
            restored=api.get("/api/dashboard").json()
            assert restored["readings"][0]==result["reading"]
            assert restored["brief"]["digest"]==result["digest"]
            print("研究、归档、五角色评审、复核、首页解读与三类跟踪通过。未到复核日，模拟未结算，任务未启用。")


if __name__ == "__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--public-data",required=True,action="store_true",help="允许访问公开证券接口")
    cli.parse_args()
    scratch=ROOT/"tmp"
    if scratch.is_symlink():
        raise SystemExit("请检查临时目录")
    scratch.mkdir(mode=0o700,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch,prefix="verify-research-") as folder:
        verify(Path(folder))
