import json
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab.workbench import agents, desktop_bundle


class AgentSessions(ServiceCase):
    def test_catalog_binding_and_handoff(self):
        catalog = self.api.get("/api/agents").json()
        ids = {x["id"] for x in catalog["items"]}
        self.assertEqual(len(ids), 7)
        self.assertEqual(ids, set(agents.catalog()))
        self.assertNotIn("prompt", catalog["items"][0])
        for key in [None, "valuation"]:
            body = {"title":"研究"}
            if key:
                body["agent_id"] = key
            created = self.api.post("/api/sessions", json=body).json()
            self.assertEqual(created["agent_id"], key or catalog["default"])
            chat = self.app.state.chat
            moved = chat.transfer(created["id"], "desktop", created["epoch"])
            self.assertEqual(moved["agent_id"], created["agent_id"])
            self.assertEqual(chat.transfer(created["id"], "web", moved["epoch"])["agent_id"],
                             created["agent_id"])
        self.assertEqual(self.api.post("/api/sessions", json={"title": "异常","agent_id": "invalid"}).status_code, 400)
        self.assertEqual(self.api.post("/api/sessions", json={"title": "异常","agent_id": "../path"}).status_code, 422)

    def test_role_sent_to_runtime_and_no_mid_session_change(self):
        captured = []
        async def respond(*args, **options):
            captured.append(options["agent_id"])
        with patch.object(self.app.state.chat.catalog, "resolve") as resolve:
            resolve.return_value.provider = "fixture"
            resolve.return_value.model = "offline"
            resolve.return_value.runner.side_effect = lambda **kwargs: lambda *a: respond(*a, **kwargs)
            key = self.api.post("/api/sessions",json={"title": "财务", "agent_id": "financial-analysis"}).json()["id"]
            path = "/api/sessions/" + key
            body = {"request_id": "same", "message": "测试"}
            self.assertEqual(self.api.post(path+"/turns", json=dict(body,agent_id="valuation")).status_code,422)
            self.assertEqual(self.api.post(path+"/turns", json=body).status_code,200)
            self.api.get(path+"/events")
            self.assertEqual(captured, ["financial-analysis"])

    def test_desktop_bundle_synchronized_and_opt_in(self):
        target = desktop_bundle.TARGET
        package = json.loads((target/"package.json").read_text())
        bundled = (target/package["dsh"]["bundle"]["patch"]).read_text()
        self.assertEqual(bundled, desktop_bundle.render())
        rows, = json.loads(bundled)
        self.assertEqual(set(rows), {"insert"})
        self.assertEqual({r["config"]["id"] for r in rows["insert"]},
                         {"eal-"+key for key in agents.catalog()})
        for row in rows["insert"]:
            self.assertEqual(row["name"], "@deepseek-ai/dsh-agent-preset")
        self.assertNotIn(str(desktop_bundle.ROOT), bundled)
