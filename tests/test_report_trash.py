"""Only the confirmed, unreferenced versions in the recycle bin can be purged."""
import json
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab.workbench import models, reports
from equity_agent_lab.workbench.store import Conflict, Store


class TrashTests(ServiceCase):
    def save(self, key):
        return reports.create_document(self.store, request_id=key, title="测试报告", excerpt="独立结论",
                                       summary="摘要", source="合成材料", evidence_date="2025-01-17",
                                       symbol="600519")["id"]

    def change(self, key, deleted=True):
        return self.api.post("/api/reports/" + key + "/status", json={"deleted": deleted})

    def preview(self, ids):
        return self.api.post("/api/reports/trash/preview", json={"ids": ids})

    def confirm(self, ids, plan, confirmed=True):
        return self.api.post("/api/reports/trash/purge",
                             json={"ids": ids, "approval": plan["approval"], "confirmed": confirmed})

    def test_only_confirmed_versions_are_erased_and_old_requests_cannot_resurrect_them(self):
        first, second = self.save("first"), self.save("second")
        self.assertEqual(self.preview([first]).status_code, 409)
        self.change(first).raise_for_status()
        self.assertEqual(self.preview([]).status_code, 422)
        self.assertEqual(self.preview([first, first]).status_code, 400)
        plan = self.preview([first]).json()
        self.assertFalse(plan["blocked"])
        self.assertEqual(self.confirm([first], plan, False).status_code, 400)
        self.assertEqual(self.confirm([first], plan, 1).status_code, 422)
        self.change(second).raise_for_status()
        self.assertEqual(self.confirm([first, second], plan).status_code, 409)
        self.assertEqual(self.confirm([first], plan).json(), {"removed": 1, "blocked": {}})
        self.assertEqual(self.confirm([first], plan).status_code, 409)
        self.assertEqual(self.change(first, False).status_code, 400)
        self.assertIsNone(self.store.find("reports", first))
        self.assertEqual([row["id"] for row in self.api.get("/api/reports").json()], [second])
        self.assertEqual([row["id"] for row in self.api.get("/api/viewpoints/sources").json()], [second])
        self.assertNotIn("独立结论", str(self.store.get("report_status", first)))
        with self.assertRaises(Conflict):
            self.save("first")
        self.change(second, False).raise_for_status()

    def test_restored_then_recycled_or_new_links_require_another_preview(self):
        key = self.save("one")
        self.change(key).raise_for_status()
        plan = self.preview([key]).json()
        self.change(key, False).raise_for_status()
        self.assertEqual(self.confirm([key], plan).status_code, 409)
        self.change(key).raise_for_status()
        self.assertEqual(self.confirm([key], plan).status_code, 409)
        plan = self.preview([key]).json()
        self.store.put("viewpoints", "linked", {"report_id": key})
        self.assertEqual(self.confirm([key], plan).status_code, 409)
        blocked = self.preview([key]).json()
        self.assertIn(key, blocked["blocked"])
        self.assertEqual(self.confirm([key], blocked).status_code, 409)
        self.assertEqual(reports.get_report(self.store, key)["excerpt"], "独立结论")

    def test_mixed_bin_keeps_referenced_documents(self):
        selected = []
        for kind, link in (
            ("theses", lambda key: {"origin": {"kind": "report", "id": key}}),
            ("viewpoints", lambda key: {"report_id": key}),
            ("deadlines", lambda key: {"report_id": key}),
            ("routine_runs", lambda key: {"reports": [{"report_id": key}]}),
            ("archives", lambda key: {"saved": {"report": key}}),
            ("sessions", lambda key: {"context": {"kind": "report", "id": key}}),
        ):
            key = self.save(kind)
            self.store.put(kind, "linked", link(key))
            self.change(key).raise_for_status()
            selected.append(key)
        free = self.save("free")
        self.change(free).raise_for_status()
        ids = [free, *selected]
        plan = self.preview(ids).json()
        self.assertEqual(set(plan["blocked"]), set(selected))
        self.assertEqual(self.confirm(ids, plan).json(), {"removed": 1, "blocked": plan["blocked"]})
        self.assertIsNone(self.store.find("reports", free))
        for key in selected:
            self.change(key, False).raise_for_status()
            self.assertEqual(reports.get_active_report(self.store, key)["excerpt"], "独立结论")

    def test_archived_discussion_protects_document_until_session_deletion(self):
        key = self.save("discussion")
        session = self.api.post("/api/sessions", json={
            "title": "讨论", "context": {"kind": "report", "id": key}}).json()
        path = "/api/sessions/" + session["id"] + "/status"
        self.api.post(path, json={"action": "archive", "epoch": 1}).raise_for_status()
        self.change(key).raise_for_status()
        archived = self.preview([key]).json()
        self.assertIn(key, archived["blocked"])
        self.api.post(path, json={"action": "delete", "epoch": 2}).raise_for_status()
        self.assertEqual(self.confirm([key], archived).status_code, 409)
        new = self.preview([key]).json()
        self.assertFalse(new["blocked"])
        self.assertEqual(self.confirm([key], new).json()["removed"], 1)

    def test_version_discussion_releases_only_internal_references(self):
        async def answer(prompt, resume, emit, approve):
            emit("delta", "归档结论")

        self.app.state.chat.run = answer
        first = self.save("first")
        session = self.api.post("/api/sessions", json={
            "title": "讨论", "context": {"kind": "report", "id": first}}).json()
        path = "/api/sessions/" + session["id"]
        self.api.post(path + "/turns", json={"request_id": "one", "message": "测试"}).raise_for_status()
        self.api.get(path + "/events").raise_for_status()
        body = {"session_id": session["id"], "turn": "one", "title": "测试报告", "excerpt": "归档结论",
                "authorized": True, "evidence_date": "2025-01-17", "source": "合成材料"}
        last = self.api.post("/api/reports", json=dict(body, previous_id=first)).raise_for_status().json()["id"]
        other = self.api.post("/api/reports", json=dict(body, title="另一份结论")).raise_for_status().json()["id"]
        self.api.post(path + "/status", json={"action": "delete", "epoch": 1}).raise_for_status()
        for key in [first, last, other]:
            self.change(key).raise_for_status()
        ids = [first, last]
        self.assertEqual(set(self.preview(ids).json()["blocked"]), set(ids))
        self.assertEqual(self.confirm([other], self.preview([other]).json()).json()["removed"], 1)
        self.assertIn(first, self.preview([first]).json()["blocked"])
        self.assertEqual(self.confirm(ids, self.preview(ids).json()).json()["removed"], 2)

    def test_versions_clear_together_or_not_at_all(self):
        async def answer(prompt, resume, emit, approve):
            emit("delta", "归档结论")

        self.app.state.chat.run = answer
        sid = self.api.post("/api/sessions", json={"title": "研究"}).json()["id"]
        self.api.post("/api/sessions/" + sid + "/turns", json={"request_id": "one", "message": "测试"}).raise_for_status()
        self.api.get("/api/sessions/" + sid + "/events").raise_for_status()
        body = {"session_id": sid, "turn": "one", "title": "版本测试", "excerpt": "归档结论",
                "authorized": True, "evidence_date": "2025-01-17", "source": "合成材料"}
        first = self.api.post("/api/reports", json=body).json()["id"]
        last = self.api.post("/api/reports", json=dict(body, previous_id=first)).json()["id"]
        self.change(first).raise_for_status()
        self.assertIn(first, self.preview([first]).json()["blocked"])
        self.change(last).raise_for_status()
        self.assertIn(last, self.preview([last]).json()["blocked"])
        ids = [first, last]
        plan = self.preview(ids).json()
        self.assertFalse(plan["blocked"])
        self.assertEqual(self.confirm(ids, plan).json()["removed"], 2)
        self.assertEqual(self.api.post("/api/reports", json=body).status_code, 409)
        self.assertFalse(self.store.all("reports"))

    def test_interrupted_batch_rolls_back_every_version(self):
        ids = [self.save(key) for key in ("one", "two")]
        for key in ids:
            self.change(key).raise_for_status()
        plan = self.preview(ids).json()
        erase = Store.erase
        erased = []

        def fail(tx, kind, key, rev):
            erase(tx, kind, key, rev)
            erased.append(key)
            if len(erased) == 2:
                raise Conflict("模拟删除中断")

        with patch.object(Store, "erase", fail):
            self.assertEqual(self.confirm(ids, plan).status_code, 409)
        self.assertEqual(self.preview(ids).json(), plan)
        self.assertEqual(self.confirm(ids, plan).json()["removed"], 2)

    def test_full_text_is_removed_from_local_database_pages(self):
        mark = "完整文档标记"
        key = reports.create_document(self.store, request_id="large", title="长文",
                                      excerpt=mark * 3000, summary="摘要", source="合成材料",
                                      evidence_date="2025-01-17")["id"]
        self.change(key).raise_for_status()
        self.assertIn(mark.encode(), self.store.path.read_bytes())
        self.confirm([key], self.preview([key]).json()).raise_for_status()
        self.assertNotIn(mark.encode(), self.store.path.read_bytes())

    def test_analysis_and_import_retries_do_not_call_external_services_again(self):
        analysis = {"request_id": "stock", "symbol": "600519", "kind": "technical"}
        catalog = self.app.state.chat.catalog
        catalog._register(models.FileModel(provider="offline", model="draft"), "file")
        model = catalog.defaults["investment-assistant"] = next(iter(catalog.routes))
        source = {"request_id": "file", "title": "测试", "source": "合成材料", "text": "原文段落",
                  "authorized": True, "model_id": model, "model_rev": catalog.rev}
        sample = {"as_of": "2025-01-17", "source": "synthetic", "values": [{"label": "MA20", "value": "12"}],
                  "warnings": []}
        answer = json.dumps({"summary": "摘要", "body": "研究结论", "edges": []})
        with patch("equity_agent_lab.workbench.watch.snapshot", return_value=sample) as load, \
                patch("equity_agent_lab.workbench.writing.generate", return_value=answer) as generate:
            requests = [("/api/analysis", analysis), ("/api/sources/organize", source)]
            ids = [self.api.post(path, json=body).json()["id"] for path, body in requests]
            for key in ids:
                self.change(key).raise_for_status()
            self.confirm(ids, self.preview(ids).json()).raise_for_status()
            for path, body in requests:
                self.assertEqual(self.api.post(path, json=body).status_code, 409)
            load.assert_called_once()
            generate.assert_awaited_once()
        for kind in ("stock_analyses", "imports"):
            marker, = self.store.all(kind)
            self.assertTrue(marker["purged"])
            self.assertNotIn("report_id", marker)
