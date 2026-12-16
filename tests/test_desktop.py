import asyncio
import json
import tempfile
import time
from pathlib import Path

from lab_case import ServiceCase
from fastapi.testclient import TestClient
from equity_agent_lab.workbench import desktop, mcp
from equity_agent_lab.workbench.app import create_app


async def runtime(prompt, resume, emit, approve):
    emit("session", "isolated")
    if prompt == "request":
        await approve("只读操作")
    else:
        await asyncio.sleep(60)


class Desktop(ServiceCase):
    def test_render_install_and_rollback(self):
        path = self.root / "extension.yml"
        desktop.configure(path, True)
        desktop.configure(path, True)
        config = json.loads(path.read_text())[0]["insert"][0]["config"]
        self.assertEqual(config["args"][-1], "--desktop")
        self.assertEqual(config["serverName"], "equity-desktop")
        self.assertNotIn("approval", mcp.DESKTOP)
        desktop.configure(path, False)
        self.assertFalse(path.exists())
        path.write_text("other")
        for enabled in (False, True):
            with self.assertRaises(ValueError):
                desktop.configure(path, enabled)
        self.assertEqual(path.read_text(), "other")
        self.assertEqual(self.api.get("/api/desktop/sessions").status_code, 403)

    def test_history_and_grants_are_not_shared_on_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            keyfile = Path(tmp)/"data/desktop.token"
            with TestClient(create_app(tmp, runtime, bridge=True), base_url="http://127.0.0.1") as client:
                self.assertEqual(keyfile.stat().st_mode & 0o777, 0o600)
                auth = {"X-Lab-Desktop": desktop.read_token(keyfile)}
                client.headers["X-Lab-Token"] = client.get("/api/bootstrap").json()["token"]
                sid = client.post("/api/sessions",json=dict(title="研究")).json()["id"]
                path = "/api/sessions/" + sid
                remote = "/api/desktop/sessions/" + sid
                self.assertEqual(client.get("/api/desktop/sessions").status_code, 403)
                self.assertEqual(client.get("/api/desktop/sessions",headers=auth).json(), [])
                body = dict(request_id="new",message="request",epoch=1)
                self.assertEqual(client.post(remote+"/turns",json=body,headers=auth).status_code,409)
                client.post(path+"/handoff",json=dict(owner="desktop",epoch=1)).raise_for_status()
                body["epoch"] = 2
                client.post(remote+"/turns",json=body,headers=auth).raise_for_status()
                self.assertEqual(client.post(path+"/cancel",json=dict(turn="new",epoch=2)).status_code,409)
                self.assertEqual(client.post(path+"/handoff",json=dict(owner="web",epoch=1)).status_code,409)
                for _ in range(100):
                    state = client.post(remote+"/status",json={"epoch":2},headers=auth).json()
                    if state["awaiting_user"]:
                        break
                    time.sleep(.01)
                self.assertTrue(state["awaiting_user"])
                self.assertNotIn("approval_id", state)
                stream = client.app.state.chat.streams[sid]
                data = dict(turn="new",approval_id=stream.pending[0],allow=True,epoch=2)
                self.assertEqual(client.post(path+"/approval",json=data).status_code,409)
                client.post(path+"/handoff",json=dict(owner="web",epoch=2)).raise_for_status()
                self.assertEqual(client.post(remote+"/cancel",json=dict(turn="new",epoch=2),headers=auth).status_code,409)
                client.post(path+"/approval",json=dict(data,epoch=3)).raise_for_status()
                events = [json.loads(line)["type"] for line in client.get(path+"/events").iter_lines()]
                self.assertEqual(events, ["user","approval","decision","done"])
                client.post(path+"/handoff",json=dict(owner="desktop",epoch=3)).raise_for_status()
                client.post(remote+"/release",json={"epoch":4},headers=auth).raise_for_status()
                client.post(path+"/handoff",json=dict(owner="desktop",epoch=5)).raise_for_status()
            self.assertFalse(keyfile.exists())
            with TestClient(create_app(tmp, runtime, bridge=False), base_url="http://127.0.0.1") as client:
                client.headers["X-Lab-Token"] = client.get("/api/bootstrap").json()["token"]
                row = client.get("/api/sessions").json()[0]
                self.assertEqual((row["owner"], row["epoch"]), ("web", 7))
                self.assertEqual(client.get("/api/desktop/sessions",headers=auth).status_code,403)

    def test_foreign_token_file_is_never_overwritten_or_removed(self):
        path = self.store.path.parent / "desktop.token"
        path.write_text("a"*64)
        path.chmod(0o600)
        with desktop.channel(self.store, False):
            self.assertEqual(path.read_text(), "a"*64)
        with self.assertRaises(ValueError), desktop.channel(self.store, True):
            self.fail("should reject foreign token")
        self.assertEqual(path.read_text(), "a"*64)
