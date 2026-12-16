import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path

try:
    from fastapi.testclient import TestClient
    import httpx
except (ModuleNotFoundError, RuntimeError) as exc:
    raise unittest.SkipTest("安装项目 workbench,test 可选依赖后测试") from exc

from equity_agent_lab.workbench.app import create_app
from equity_agent_lab.workbench.mcp import dispatch


async def fake(message, resume, emit, approve):
    emit("session", "session-test")
    emit("delta", "继续" if resume else "开始")
    emit("tool", "replay")
    if message == "失败":
        raise RuntimeError("test-secret")
    if message == "暂停":
        await asyncio.sleep(60)
    elif message == "审批":
        emit("delta", str(await approve("replay")))


class Workbench(unittest.TestCase):
    def test_desktop_gpt_requires_opt_in_and_respects_disable(self):
        import os
        from unittest.mock import patch
        from equity_agent_lab.workbench import app
        model = dict(id="gpt-example", contextWindow=8000, maxTokens=500)
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "ROOT", Path(tmp)), \
                patch.dict(os.environ, {}, clear=True):
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "data/desktop-gpt.json").write_text(json.dumps(model))
            for disabled in (False, True):
                if disabled:
                    os.environ["EAL_DSH_ENABLED"] = "0"
                with TestClient(create_app(root), base_url="http://127.0.0.1") as client:
                    auth = client.get("/api/bootstrap").json()
                    self.assertEqual(auth["model"], None if disabled else "gpt-example")
                    self.assertEqual(set(auth), {"model", "token", "desktop"})

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.app = create_app(self.root, fake)
        self.api = TestClient(self.app, base_url="http://127.0.0.1")
        self.api.__enter__()
        self.addCleanup(self.api.__exit__, None, None, None)
        self.api.headers["X-Lab-Token"] = self.api.get("/api/bootstrap").json()["token"]
        self.path = "/api/sessions/" + self.api.post("/api/sessions", json={"title": "研究"}).json()["id"]

    def turn(self, message="你好", key="t"):
        return self.api.post(self.path + "/turns", json={"message": message, "request_id": key})

    def events(self, after=0):
        response = self.api.get(self.path + "/events?after=" + str(after))
        return [json.loads(line) for line in response.text.splitlines()]

    def test_exclusive_cancel_resume(self):
        self.assertEqual(self.turn("暂停").status_code, 200)
        self.assertEqual(self.turn("暂停").status_code, 200)
        self.assertEqual(self.turn().status_code, 409)
        self.assertEqual(self.turn(key="other").status_code, 409)
        self.assertEqual(self.api.post(self.path + "/cancel", json={"turn": "t"}).status_code, 200)
        self.assertEqual([e["type"] for e in self.events()], ["user", "delta", "tool", "cancelled"])
        self.turn("失败", "other")
        events = self.events(4)
        self.assertEqual(events[1]["text"], "继续")
        self.assertEqual(events[-1]["type"], "error")
        self.assertNotIn("test-secret", str(events))
        self.assertNotIn("暂停".encode(), (self.root / "data/lab.sqlite3").read_bytes())

    def test_approval(self):
        for allow in (True, False):
            key = str(allow)
            self.turn("审批", key)
            stream = self.app.state.chat.streams[self.path.split("/")[-1]]
            for _ in range(100):
                if stream.pending:
                    break
                time.sleep(.01)
            data = {"allow": allow, "turn": key, "approval_id": stream.pending[0]}
            self.assertEqual(self.api.post(self.path + "/approval", json=data).status_code, 200)
            self.assertEqual(self.api.post(self.path + "/approval", json=data).status_code, 409)
            self.assertEqual(self.events()[-2]["text"], key)

    def test_local_only(self):
        for header in ({"Origin": "https://untrusted.test"}, {"Host": "untrusted.test"},
                       {"Sec-Fetch-Site": "cross-site"}):
            self.assertEqual(self.api.get("/api/bootstrap", headers=header).status_code, 403)
        self.api.headers.clear()
        self.assertEqual(self.api.get(self.path + "/events").status_code, 403)

    def test_mcp_scope_and_replay(self):
        row = self.api.post("/api/replay").json()
        self.assertEqual(row["training"]["winner"]["name"], "three-down")
        self.assertEqual(row["out_of_sample"]["results"][0]["portfolio"]["return_pct"], .4548)
        msg = {"id": 1, "method": "tools/list"}
        self.assertNotIn("stop", str(dispatch(msg)))
        self.assertIn("stop", str(dispatch(msg, True)))
        self.assertFalse((self.root / "results").exists())

    def test_desktop_uses_same_turn(self):
        from unittest.mock import patch
        from equity_agent_lab.workbench import mcp
        import socket
        import threading
        import uvicorn
        with tempfile.TemporaryDirectory() as root, socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            url = "http://127.0.0.1:" + str(sock.getsockname()[1])
            server = uvicorn.Server(uvicorn.Config(create_app(root, fake, bridge=True), log_level="error"))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            try:
                for _ in range(300):
                    if server.started:
                        break
                    time.sleep(.01)
                self.assertTrue(server.started)
                with patch.object(mcp, "BASE", url + "/api"), patch.object(mcp, "ROOT", Path(root)), \
                        httpx.Client(base_url=url, trust_env=False) as web:
                    web.headers["X-Lab-Token"] = web.get("/api/bootstrap").json()["token"]
                    sid = web.post("/api/sessions", json={"title": "联调"}).json()["id"]
                    data = {"request_id": "desktop", "message": "暂停"}
                    path = "/api/sessions/" + sid
                    web.post(path + "/turns", json=data).raise_for_status()
                    self.assertEqual(mcp.call(mcp.DESKTOP["sessions"], {}), [])
                    web.post(path + "/handoff", json=dict(owner="desktop", epoch=1)).raise_for_status()
                    self.assertEqual(mcp.call(mcp.DESKTOP["send"], dict(data, session=sid, epoch=2)), {"id": "desktop"})
                    mcp.call(mcp.DESKTOP["stop"], {"session": sid, "turn": "desktop", "epoch":2})
                    events = [json.loads(line)["type"] for line in web.get(path + "/events").iter_lines()]
                    self.assertEqual(events.count("user"), 1)
                    self.assertEqual(events[-1], "cancelled")
                    self.assertEqual(mcp.call(mcp.TOOLS["replay"], {})["method"], "holdout-v1")
            finally:
                server.should_exit = True
                thread.join(5)


    def test_context_version_replay_and_restart(self):
        from equity_agent_lab.periodic import run_job
        result = run_job(Path("examples/jobs/holdout.json"), directory=self.root / "results")
        digest = result["run_sha256"]
        items = self.api.get("/api/strategies").json()
        spec = next(x for x in items if x["name"] == "three-down")
        key = spec.pop("id")
        rows = self.api.get("/api/strategies/" + key + "/records").json()
        self.assertEqual([r["id"] for r in rows], [digest])
        self.assertTrue(rows[0]["synthetic"])
        self.assertTrue(self.api.get("/api/records").json()["records"][0]["synthetic"])
        self.assertEqual(self.api.get("/api/records/" + digest).json(), result)
        spec["version"] = 2
        self.assertEqual(self.api.post("/api/strategies", json=spec).status_code, 200)
        self.assertEqual(self.api.post("/api/strategies", json=spec).status_code, 409)
        bad = {"title":"研究", "context":{"kind":"record", "id":"invented"}}
        self.assertEqual(self.api.post("/api/sessions", json=bad).status_code, 400)
        captured = []

        async def capture(message, resume, emit, approve):
            captured.append((message, resume))
            emit("session", "session-context")
        self.app.state.chat.run = capture
        for kind, ref in [("record", digest), ("strategy", key)]:
            obj = {"title":"研究", "context":{"kind":kind, "id":ref}}
            sid = self.api.post("/api/sessions", json=obj).json()["id"]
            self.path = "/api/sessions/" + sid
            self.turn()
            self.events()
            self.assertIn(ref, captured[-1][0])
            if kind == "record":
                self.assertIn('"synthetic": true', captured[-1][0])
            self.assertNotIn("histories", captured[-1][0])
        self.assertIn('"version": 1', captured[-1][0])
        from equity_agent_lab.workbench.chat import Chat
        from equity_agent_lab.workbench.store import Store
        async def restart():
            chat = Chat(Store(self.root), capture)
            chat.send(sid, "another", "再问")
            await chat.streams[sid].task
        asyncio.run(restart())
        self.assertEqual(captured[-1][1], "session-context")
        self.assertIn(key, captured[-1][0])


    def test_context_filters_untrusted_results(self):
        from equity_agent_lab.workbench.context import project
        from equity_agent_lab.periodic import run_job
        from equity_agent_lab.providers import read_json
        spec = read_json(Path("strategies/three-down.json"))
        daily = project({"method": "daily-long-v1", "strategy": spec, "symbol": "private",
                         "metrics": {"return_pct": 1, "net_profit": "private", "raw": "private"}})
        self.assertEqual(daily["metrics"], {"return_pct": 1})
        self.assertNotIn("private", str(daily))
        row = run_job(Path("examples/jobs/holdout.json"))
        row["out_of_sample"]["results"][0]["portfolio"]["payload"] = "private"
        row["training"]["winner"]["extra"] = "private"
        self.assertNotIn("private", str(project(row)))
        summary = project({"method": "close-summary-v1", "return_pct": 10, "source": "private"})
        self.assertEqual(summary, {"method": "close-summary-v1", "return_pct": 10})
        review = run_job(Path("examples/jobs/review.json"))
        self.assertEqual(len(project(review)["companies"]), 2)
        review["companies"][0]["status"] = "partial"
        self.assertEqual(project(review)["companies"][0]["status"], "partial")
