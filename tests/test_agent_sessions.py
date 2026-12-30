import json
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab.workbench import agents


class AgentSessions(ServiceCase):
    def test_catalog_binding(self):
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

    @unittest.skipUnless(shutil.which("node"), "需要 Node 测试原生 Desktop 插件")
    def test_desktop_plugin_uses_current_roles(self):
        root = Path(__file__).resolve().parents[1]
        module = "./integrations/dsh/equity-presets/index.mjs"
        source = f"""
            import {{ definitions }} from '{module}';
            console.log(JSON.stringify(definitions([{{id:"persona"}}])));
        """
        rows = json.loads(subprocess.check_output(
            ["node", "--input-type=module", "-e", source], cwd=root))
        catalog = agents.catalog()
        specialists = catalog[agents.DEFAULT_AGENT]["children"]
        self.assertEqual([r["id"] for r in rows], ["eal-" + key for key in specialists])
        for key, row in zip(specialists, rows):
            self.assertEqual(row["name"], catalog[key]["label"])
            self.assertIn(catalog[key]["prompt"], row["plugins"][0]["config"]["prefix"])
        self.assertNotIn(str(root), json.dumps(rows))
        subprocess.run(["node", "--test", "tests/test_desktop_presets.mjs"], cwd=root,
                       check=True, stdout=subprocess.DEVNULL)
