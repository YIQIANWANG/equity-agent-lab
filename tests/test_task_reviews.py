"""Task-scoped authorization and idempotency over the original five-role review panel."""
import asyncio
import json
import sqlite3
import threading
import time
from contextlib import closing
from uuid import uuid4

from lab_case import ServiceCase
from review_fixture import review_reply
from test_drafts import ANSWER, FACT
from test_facts import report

from equity_agent_lab.backtest.data import fingerprint
from equity_agent_lab.workbench import facts, models, review_evidence


class TaskReviews(ServiceCase):
    def setUp(self):
        super().setUp()
        self.chat = self.app.state.chat
        self.facts = [FACT]
        self.calls, self.pause = [], False
        self.waiting = threading.Event()
        self.chat.run = self.respond
        for name in ("one", "two"):
            self.chat.catalog._register(models.FileModel(provider="fixture", model=name), "file")
        self.model, self.other = list(self.chat.catalog.routes)[-2:]
        self.chat.catalog.defaults["equity-research"] = self.model
        self.key = self.post("/api/sessions", {"title": "合成归档", "model_id": self.model})["id"]
        self.path = "/api/sessions/" + self.key
        self.post(self.path + "/turns", {"request_id": "request", "message": "分析合成公司600001"})
        self.api.get(self.path + "/events").raise_for_status()
        self.task = self.api.get(self.path + "/task").json()["task"]
        self.query = {"task_id": self.task["id"], "epoch": 1, "model_id": self.model}

    async def respond(self, message, resume, emit, approve):
        if not message.startswith("投研评审："):
            emit("evidence", {"symbol": "600001.SH", "rows": [{"state": "ok"}], "facts": self.facts})
            emit("delta", ANSWER)
            return
        role = message.splitlines()[0].split("：")[1]
        self.calls.append((role, resume, json.loads(message.splitlines()[-1]), await approve("test")))
        if self.pause:
            self.waiting.set()
            await asyncio.Event().wait()
        emit("delta", review_reply(role))

    def post(self, path, body, code=200):
        reply = self.api.post(path, json=body)
        self.assertIn(reply.status_code, (code,) if isinstance(code, int) else code, reply.text)
        return reply.json()

    def archive(self, *, evidence=True):
        body = {"task_id": self.task["id"], "digest": self.task["draft"]["digest"], "epoch": 1,
                "selected": ["report", "thesis"], "edits": {"support": FACT["text"]} if evidence else {}}
        approval = self.post(self.path + "/archive/preview", body)["approval"]
        saved = self.post(self.path + "/archive/confirm", dict(body, approval=approval, authorized=True))
        return saved["saved"]["thesis"]

    def prepare(self):
        plan = self.post(self.path + "/review/preview", self.query)
        return plan, dict(self.query, authorized=True, approval=plan["approval"], request_id=str(uuid4()))

    def start(self, body, code=200):
        return self.post(self.path + "/review/start", body, code)

    def delete_thesis(self, key):
        self.post(f"/api/research/thesis/{key}/delete",
                  {"confirmed": True, "updated": self.store.get("theses", key)["updated"]})

    def test_deleted_thesis_blocks_new_preview_and_pending_launch(self):
        thesis = self.archive()
        _, body = self.prepare()
        self.delete_thesis(thesis)
        self.post(self.path + "/review/preview", self.query, 409)
        self.start(body, 409)
        self.assertFalse(self.calls)
        self.assertFalse(self.store.all("reviews"))

    def test_deleted_thesis_preserves_only_the_original_review_receipt(self):
        thesis = self.archive()
        _, body = self.prepare()
        receipt = self.start(body)
        self.assertEqual(self.completed(receipt["id"])["status"], "ready")
        self.delete_thesis(thesis)
        self.assertEqual(self.start(body), receipt)
        self.start(dict(body, approval="0" * 64), 409)
        self.start(dict(body, request_id=str(uuid4())), 409)
        self.post(self.path + "/review/preview", self.query, 409)
        self.assertEqual(len(self.calls), 5)
        self.assertEqual(len(self.store.all("reviews")), 1)

    def completed(self, key):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            item = self.api.get("/api/reviews/" + key).json()
            if item.get("status") != "running":
                return item
            time.sleep(.01)
        self.fail("评审超时")

    def test_all_confirmed_fact_types_reach_the_same_five_reviews_with_original_provenance(self):
        sample = report()
        sample["sections"]["history"]["input_sha256"] = "600002" + "0" * 58
        self.facts = facts.project(sample)
        self.post(self.path + "/turns", {"request_id": "second", "message": "分析合成公司600001"})
        self.api.get(self.path + "/events").raise_for_status()
        task = self.api.get(self.path + "/task").json()["task"]
        self.query["task_id"] = task["id"]
        sides = {"quote": "context", "history": "context", "financials": "support", "valuation": "opposition"}
        selected = [{"index": i, "side": sides[f["kind"]]} for i, f in enumerate(task["draft"]["facts"])
                    if f["kind"] in sides]
        self.assertEqual(len(selected), 4)
        selection = {"task_id": task["id"], "digest": task["draft"]["digest"], "epoch": 1,
                     "selected": ["report", "thesis"], "evidence": selected, "edits": {"support": "待核假设"}}
        preview = self.post(self.path + "/archive/preview", selection)
        self.assertEqual(sum("背景证据 · " in line for line in preview["summary"]), 2)
        self.assertIn("支持待核观点 · 待核假设", preview["summary"])
        self.assertEqual(self.calls, [])
        saved = self.post(self.path + "/archive/confirm",
                          dict(selection, approval=preview["approval"], authorized=True))["saved"]
        preview, launch = self.prepare()
        packet = preview["material"]
        self.assertEqual(packet["support_note"], "待核假设")
        self.assertEqual(packet["opposition_note"], task["draft"]["opposition"])
        self.assertEqual([r["id"] for r in packet["evidence"]], ["E1", "E2", "E3", "E4"])
        self.assertEqual(preview["thesis_id"], saved["thesis"])
        self.assertCountEqual([(e["text"], e["source"], e["date"], e["side"]) for e in packet["evidence"]],
                              [(f["text"], f["source"], f["date"], sides[f["kind"]])
                               for f in self.facts if f["kind"] in sides])
        self.assertNotIn("PRIVATE", str(packet))
        self.assertEqual(self.calls, [])
        item = self.completed(self.start(launch)["id"])
        self.assertEqual(item["status"], "ready")
        self.assertEqual(len(self.calls), 5)
        self.assertTrue(all(call[2]["material"] == packet for call in self.calls))
        duplicates = item["result"]["checks"]["duplicates"]
        self.assertCountEqual([row["refs"] for row in duplicates], [["E1", "E2"], ["E2", "E3"]])

    def test_preview_does_not_start_and_confirm_keeps_all_five_results(self):
        thesis = self.archive()
        plan, body = self.prepare()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store.all("reviews"), [])
        self.assertEqual(plan["model"]["id"], self.model)
        self.assertEqual(plan["model"]["provider"], "fixture")
        self.assertEqual(plan["model"]["model"], "one")
        self.assertEqual(plan["thesis_id"], thesis)
        self.assertEqual(plan["limit"], 5)
        self.assertEqual(len(set(plan["roles"])), 5)
        self.assertIsNone(plan["existing"])
        self.assertEqual(plan["material"]["evidence"][0]["id"], "E1")
        self.assertEqual(plan["material"]["evidence"][0]["text"], FACT["text"])
        self.assertNotIn(ANSWER, str(plan))
        key = self.start(body)["id"]
        self.assertEqual(self.start(body)["id"], key)
        item = self.completed(key)
        self.assertEqual(item["status"], "ready")
        self.assertIsNone(item["confirmation"])
        self.assertEqual([r for r, *_ in self.calls], [*review_evidence.ROLES, "risk"])
        for role, resume, packet, allowed in self.calls:
            self.assertIsNone(resume)
            self.assertFalse(allowed)
            self.assertEqual(packet["material"], plan["material"])
            self.assertEqual("opinions" in packet, role == "risk")
        self.assertEqual(self.prepare()[0]["existing"], key)
        self.start(dict(body, request_id=str(uuid4())), 409)
        archived = self.api.get(self.path + "/materials").json()[0]["archive"]
        self.assertEqual(archived["review_id"], key)
        confirmed = self.post("/api/reviews/" + key + "/confirm",
                              {"digest": item["digest"], "decision": "defer", "note": "等待补证", "authorized": True})
        self.assertEqual(confirmed["status"], "confirmed")
        self.assertEqual(confirmed["result"], item["result"])
        self.assertEqual(self.start(body)["id"], key)
        self.assertEqual(len(self.calls), 5)
        self.assertEqual(len(self.store.all("reviews")), 1)

    def test_no_archive_or_only_gaps_cannot_start(self):
        self.post(self.path + "/review/preview", self.query, (400, 409))
        self.archive(evidence=False)
        self.post(self.path + "/review/preview", self.query, 400)
        self.assertFalse(self.calls)
        self.assertFalse(self.store.all("reviews"))

    def test_model_approval_and_session_version_bound_to_preview(self):
        self.archive()
        plan, body = self.prepare()
        path = self.path + "/review/start"
        response = self.api.post(path, json=body, headers={"X-Lab-Token": "other"})
        self.assertEqual(response.status_code, 403)
        self.start(dict(body, authorized=False), 400)
        self.start(dict(body, authorized=1), 422)
        self.start(dict(body, material=plan["material"]), 422)
        self.start(dict(body, approval="0" * 64), 409)
        self.start(dict(body, model_id=self.other), 409)
        other = self.post("/api/sessions", {"title": "另一会话"})["id"]
        self.post("/api/sessions/" + other + "/review/start", body, (400, 409))
        self.chat.change_status(self.key, "archive", 1)
        self.start(body, 409)
        self.chat.change_status(self.key, "restore", 2)
        self.start(dict(body, epoch=3), 409)
        self.assertFalse(self.calls)
        self.assertFalse(self.store.all("reviews"))

    def test_default_route_change_and_unavailable_route_prevent_launch(self):
        self.archive()
        self.query.pop("model_id")
        preview, body = self.prepare()
        self.assertEqual(preview["model"]["id"], self.model)
        self.chat.catalog.defaults["equity-research"] = self.other
        self.start(body, 409)
        self.post(self.path + "/review/preview", dict(self.query, model_id="0" * 32), 409)
        self.assertFalse(self.calls)
        self.assertFalse(self.store.all("reviews"))

    def test_material_substitution_invalidates_prior_authorization(self):
        key = self.archive()
        _, body = self.prepare()
        row = self.store.get("theses", key)
        # Replace a synthetic row with individually valid but different content.
        # A check of the record digest alone must not authorize new material.
        row["hypothesis"] = "已改动的假设"
        row["digest"] = fingerprint({k: v for k, v in row.items() if k not in ("id", "rev", "digest")})
        with closing(sqlite3.connect(self.store.path)) as conn, conn:
            conn.execute("UPDATE records SET body=? WHERE kind='theses' AND id=?", (json.dumps(row), key))
        self.start(body, 409)
        self.assertFalse(self.calls)
        self.assertFalse(self.store.all("reviews"))

    def test_cancel_then_retry_same_request_does_not_restart(self):
        self.archive()
        self.pause = True
        _, body = self.prepare()
        key = self.start(body)["id"]
        self.assertTrue(self.waiting.wait(3))
        self.assertEqual(self.start(body)["id"], key)
        cancelled = self.post("/api/reviews/" + key + "/cancel", {})
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertIsNone(cancelled["result"])
        self.assertEqual(self.start(body)["id"], key)
        self.assertEqual(self.completed(key)["status"], "cancelled")
        self.start(dict(body, request_id=str(uuid4())), 409)
        self.assertEqual(len(self.calls), 1)
