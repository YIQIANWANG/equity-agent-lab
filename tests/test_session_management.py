"""M39. No model calls or real user records."""
import asyncio
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab.workbench.models import FileModel


class SessionManagement(ServiceCase):
    def post(self, path="", status=200, **body):
        response = self.api.post("/api/sessions" + path, json=body)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_preview_is_read_only_and_first_create_is_idempotent(self):
        req = {"title": "测试", "request_id": "create-1", "context": {"kind": "strategy", "id": self.ids[0]}}
        for _ in range(2):
            preview = self.post("/preview", **req)
            self.assertEqual(preview["id"], "")
            self.assertIn("v1", preview["context"]["label"])
        self.assertEqual(self.store.all("sessions"), [])
        created = self.post(**req)
        self.assertFalse(created["sent"])
        self.assertEqual(self.post(**req), created)
        self.post(status=409, **dict(req, title="更改"))
        self.assertEqual(len(self.store.all("sessions")), 1)

    def test_material_entry_points_share_assistant_model_and_preserve_legacy_bindings(self):
        catalog = self.app.state.chat.catalog
        for role in ("stock", "chat", "strategy"):
            catalog._register(FileModel(provider="fixture", model=role), "file")
        models = {route.model: route.id for route in catalog.routes.values()}
        catalog.defaults.update({"investment-assistant": models["chat"], "equity-research": models["stock"],
                                 "strategy-research": models["strategy"]})
        self.store.put("sessions", "legacy", {"title": "旧会话", "role": "stock",
                                                   "model_id": models["stock"], "resume": "not-public"})
        with patch("equity_agent_lab.workbench.chat.resolve", return_value=("材料", {"rev": 1})):
            for kind, role in (("watch", "stock"), ("thesis", "chat"), ("report", "chat"),
                               ("review", "chat"), ("chain", "chat"), ("retrospective", "chat"),
                               ("brief", "chat"), ("record", "strategy"), ("strategy", "strategy")):
                context = {"kind": kind, "id": "ref"}
                if kind == "watch":
                    context["rev"] = 1
                for path in ("/preview", ""):
                    row = self.post(path, title="研究", context=context, agent_id="valuation")
                    self.assertTrue(row["auto_dispatch"])
                    self.assertEqual((row["role"], row["model_id"], row["agent_id"]),
                                     (role, models["chat"], "investment-assistant"))
        rows = self.api.get("/api/sessions").json()
        old = next(r for r in rows if r["id"] == "legacy")
        self.assertEqual(old["model_id"], models["stock"])
        self.assertTrue(old["sent"])
        self.assertNotIn("not-public", str(rows))

    def test_persistent_turns_archive_restore_and_delete(self):
        row = self.post(title="分析", request_id="create")
        key = row["id"]
        path = "/" + key
        self.store.put("turns", key + "/first", {"digest": "test"})
        saved, = self.api.get("/api/sessions").json()
        self.assertTrue(saved["sent"])
        self.assertEqual(saved["seq"], 0)
        item = self.post(path+"/status", action="archive", epoch=1)
        self.assertTrue(item["archived"])
        self.post(path+"/turns", 409, message="重发", request_id="r", epoch=2)
        self.post(path+"/status", 409, action="restore", epoch=1)
        self.post(path+"/status", 409, action="archive", epoch=2)
        item = self.post(path+"/status", action="restore", epoch=2)
        self.assertFalse(item["archived"])
        self.post(path+"/status", action="delete", epoch=3)
        self.assertEqual(self.api.get("/api/sessions").json(), [])
        self.assertEqual(self.api.get("/api/sessions"+path+"/events").status_code, 409)
        self.post(path+"/turns", 409, message="重发", request_id="r", epoch=4)
        self.post(status=409, title="分析", request_id="create")
        self.assertTrue(self.store.latest_turn(key))

    def test_deleting_one_session_invalidates_all_its_unsaved_materials(self):
        async def answer(message, resume, emit, approve):
            emit("delta", "仅用于回归验证")

        chat = self.app.state.chat
        chat.run = answer
        first, second = ["/" + self.post(title=name)["id"] for name in ("甲", "乙")]
        with patch("equity_agent_lab.workbench.chat.drafts.compose", return_value={"title": "待核"}):
            for path in (first, second):
                for turn, message in (("a", "帮我分析贵州茅台"), ("b", "预览策略，连续下跌三天买入")):
                    self.post(path + "/turns", request_id=turn, message=message)
                    self.api.get("/api/sessions" + path + "/events").raise_for_status()
        self.assertEqual((len(chat.drafts), len(chat.experiments)), (2, 2))
        self.post(first + "/status", action="delete")
        for endpoint in ("events", "task", "materials"):
            self.assertEqual(self.api.get("/api/sessions" + first + "/" + endpoint).status_code, 409)
        self.assertEqual((len(chat.drafts), len(chat.experiments)), (1, 1))
        items = self.api.get("/api/sessions" + second + "/materials").json()
        self.assertTrue(any("draft" in item for item in items))
        self.assertTrue(any("strategy" in item for item in items))
        self.assertEqual(len(self.store.session_turns(first[1:])), 2)

    def test_desktop_and_live_turn_exclude_archive_or_delete(self):
        async def busy(*args):
            await asyncio.sleep(60)
        chat = self.app.state.chat
        chat.run = busy
        sid = self.post(title="分析")["id"]
        path = "/" + sid
        chat.transfer(sid, "desktop", 1)
        self.post(path+"/status", 409, action="delete", epoch=2)
        chat.transfer(sid, "web", 2)
        self.post(path+"/turns", request_id="run", message="运行", epoch=3)
        for action in ("archive", "delete"):
            self.post(path+"/status", 409, action=action, epoch=3)
        self.post(path+"/cancel", turn="run", epoch=3)
        self.api.get("/api/sessions" + path + "/events").raise_for_status()
        self.post(path+"/status", action="archive", epoch=3)
        with self.assertRaises(ValueError):
            chat.transfer(sid, "desktop", 4)
