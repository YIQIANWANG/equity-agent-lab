"""Offline end-to-end review workflow with real HTTP, storage and model routing."""
import asyncio
import json
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from threading import Barrier, Event
from unittest.mock import patch
from uuid import uuid4

from lab_case import TestClient, create_app
from review_fixture import review_reply

from equity_agent_lab.workbench import context, runtime
from equity_agent_lab.workbench.store import Store


class Reviews(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.store = Store(self.root)
        (self.root / "data/models.json").write_text(json.dumps([
            {"provider": "fixture", "model": "offline", "input_rate": 1, "output_rate": 2}]))
        (self.root / "data/desktop-gpt.json").write_text(json.dumps(
            {"id": "gpt-fixture", "contextWindow": 4096, "maxTokens": 512}))
        self.clock = stack.enter_context(patch("equity_agent_lab.workbench.store.now",
                                               return_value="2025-01-20T02:00:00+00:00"))
        self.calls = []
        self.pause = None
        self.waiting = Event()
        self.reply = review_reply
        stack.enter_context(patch.object(runtime, "run", self.respond))
        self.addCleanup(self.disconnect)
        self.connect()
        self.gpt, self.route = [m["id"] for m in self.get("models")["models"]]
        watch = self.post("watch", symbol="600001.SH", reason="来源不应发给模型",
                          metrics=["price"], invalid_if="旧条件")
        self.thesis = {"request_id": str(uuid4()), "title": "客户结构", "hypothesis": "新客户有利于分散收入",
                       "invalid_if": "集中度不降反升", "review_on": "2025-02-10",
                       "origin": {"kind": "watch", "id": watch["id"], "version": watch["rev"]},
                       "support": [{"text": "新增合同", "source": "公告 A", "date": "2025-01-15"}],
                       "opposition": [], "opposition_gap": "缺少同期基数", "authorized": True}
        self.version = self.post("theses", **self.thesis)
        self.start = {"request_id": str(uuid4()), "thesis_id": self.version["id"], "model_id": self.route,
                      "authorized": True}

    def connect(self):
        self.app = create_app(self.root)
        self.api = TestClient(self.app, base_url="http://127.0.0.1")
        self.api.__enter__()
        self.api.headers["X-Lab-Token"] = self.get("bootstrap")["token"]

    def disconnect(self):
        self.api.__exit__(None, None, None)

    def get(self, path):
        response = self.api.get("/api/" + path)
        response.raise_for_status()
        return response.json()

    def post(self, path, expected=200, **body):
        response = self.api.post("/api/" + path, json=body)
        self.assertEqual(response.status_code, expected, response.text)
        return response.json()

    async def respond(self, prompt, resume, emit, approve, **options):
        role = prompt.splitlines()[0].split("：")[1]
        self.calls.append((role, prompt, resume, options, await approve("anything")))
        emit("session", "private-resume")
        emit("usage", {"input_tokens": 100, "output_tokens": 50})
        if role == self.pause:
            self.waiting.set()
            await asyncio.sleep(30)
        text = self.reply(role)
        emit("delta", text[:8])
        emit("delta", text[8:])

    def launch(self, **changes):
        return "reviews/" + self.post("reviews", **{**self.start, **changes})["id"]

    def wait(self, path, status="ready"):
        until = time.monotonic() + 5
        while time.monotonic() < until:
            item = self.get(path)
            if item["status"] != "running":
                self.assertEqual(item["status"], status, item)
                return item
            time.sleep(.01)
        self.fail("评审未结束")

    def test_independent_turns_fixed_material_and_metered_risk(self):
        self.post("theses", **dict(self.thesis, previous_id=self.version["id"], hypothesis="新版判断"))
        path = self.launch()
        ready = self.wait(path)
        self.assertEqual(ready["progress"], 5)
        self.assertEqual([r[0] for r in self.calls], ["bull", "bear", "industry", "finance", "risk"])
        self.assertEqual(ready["material"]["version"], 1)
        for role, prompt, resume, options, allowed in self.calls:
            self.assertIsNone(resume)
            self.assertFalse(allowed)
            self.assertEqual(options["route"][:2], ("fixture", "offline"))
            self.assertTrue(options["review"])
            self.assertFalse(options["probe"])
            packet = json.loads(prompt.splitlines()[-1])
            self.assertEqual(packet["material"], ready["material"])
            for forbidden in ["来源不应发给模型", "新版判断", "600001", "private-resume"]:
                self.assertNotIn(forbidden, prompt)
            if role == "risk":
                self.assertEqual(packet["opinions"], ready["result"]["opinions"])
                self.assertEqual(packet["checks"], ready["result"]["checks"])
            else:
                self.assertEqual(list(packet), ["material"])
                self.assertNotIn("存量风险", prompt)
        self.assertEqual(self.get("sessions"), [])
        usage = self.get("usage")["items"]
        self.assertEqual(len(usage), 5)
        self.assertTrue(all(r["role"] == "review" and r["cost_usd"] == .0002 for r in usage))
        self.assertNotIn("存量风险", str(usage))
        self.assertNotIn("result", self.get("reviews")[0])
        self.assertNotIn("material", self.get("reviews")[0])
        self.assertNotIn("private-resume", str(self.store.all("reviews")))

    def test_removing_a_manual_series_waits_for_reviews_of_earlier_versions(self):
        self.pause = "bull"
        path = self.launch()
        self.assertTrue(self.waiting.wait(timeout=5))
        revision = self.post("theses", **dict(self.thesis, previous_id=self.version["id"],
                                              request_id=str(uuid4()), hypothesis="已改为比较两期收入"))
        target = "research/thesis/" + revision["id"] + "/delete"
        body = {"confirmed": True, "updated": revision["updated"]}
        self.post(target, 409, **body)
        self.post(path + "/cancel")
        self.post(target, **body)
        self.post("reviews", 409, **dict(self.start, request_id=str(uuid4())))

    def test_request_deduplication_in_flight_and_when_ready(self):
        self.pause = "bull"
        gate = Barrier(8)

        def start(_):
            gate.wait(timeout=5)
            return self.launch()

        with ThreadPoolExecutor(8) as pool:
            paths = set(pool.map(start, range(8)))
        self.assertEqual(len(paths), 1)
        self.assertTrue(self.waiting.wait(3))
        self.post("reviews", 409, **dict(self.start, request_id=str(uuid4())))
        self.post("reviews", 409, **dict(self.start, model_id=self.gpt))
        path = paths.pop()
        self.assertEqual(self.get(path)["status"], "running")
        self.assertEqual(len(self.calls), 1)
        cancelled = self.post(path + "/cancel")
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(self.post(path + "/cancel"), cancelled)
        self.assertEqual(self.launch(), path)
        self.pause = None
        ready = self.wait(self.launch(request_id=str(uuid4()), model_id=self.gpt))
        self.post("reviews", 409, **dict(self.start, request_id=str(uuid4())))
        self.assertEqual(self.calls[-1][3]["gpt"]["id"], "gpt-fixture")
        self.assertEqual(ready["model_id"], self.gpt)
        self.assertEqual(len(self.calls), 6)
        self.assertCountEqual([r["status"] for r in self.get("usage")["items"]], ["cancelled"] + ["done"] * 5)

    def test_authority_empty_and_invalid_inputs_never_run(self):
        result = self.api.post("/api/reviews", json=self.start, headers={"X-Lab-Token": "other"})
        self.assertEqual(result.status_code, 403)
        for status, fields in [(400, {"authorized": False}), (422, {"authorized": 1}),
                               (409, {"model_id": "0" * 32}), (422, {"role": "bull"}),
                               (422, {"prompt": "other"}), (422, {"started_at": "2000-01-01"})]:
            self.post("reviews", status, **{**self.start, **fields})
        empty = self.post("theses", **dict(self.thesis, request_id=str(uuid4()), support=[], support_gap="未知"))
        self.post("reviews", 400, **dict(self.start, thesis_id=empty["id"]))
        self.clock.return_value = "2025-01-20T01:59:59+00:00"
        self.post("reviews", 409, **self.start)
        self.assertEqual((self.calls, self.get("reviews")), ([], []))

    def test_partial_outputs_never_publish_or_trigger_unapproved_retry(self):
        for failed, expected in [("bear", 2), ("risk", 5)]:
            with self.subTest(role=failed):
                self.calls.clear()
                self.reply = lambda r, failed=failed: '{"private-response": "bad"}' if r == failed else review_reply(r)
                request = str(uuid4())
                path = self.launch(request_id=request)
                item = self.wait(path, "failed")
                self.assertIsNone(item["result"])
                self.assertEqual(item["progress"], expected - 1)
                self.assertEqual(self.launch(request_id=request), path)
                self.assertEqual(len(self.calls), expected)
                self.post(path + "/confirm", 409, decision="retain", note="无法确认",
                          digest=item["digest"], authorized=True)
                self.post("sessions", 409, title="不可讨论", context={"kind": "review", "id": item["id"]})
                private = str(self.store.all("reviews")) + str(self.store.all("usage"))
                for forbidden in ["private-response", "存量风险", "private-resume"]:
                    self.assertNotIn(forbidden, private)

    def test_model_is_pinned_and_restart_does_not_resume_an_interrupted_run(self):
        self.post("models/add", rev=0, model="gpt-second", contextWindow=4096, maxTokens=512)
        model_id = self.get("models")["models"][-1]["id"]
        self.pause = "risk"
        path = self.launch(model_id=model_id)
        self.assertTrue(self.waiting.wait(4))
        self.post("models/remove", 409, id=model_id, rev=1)
        self.disconnect()
        self.connect()
        self.assertEqual(self.wait(path, "failed")["progress"], 4)
        self.assertEqual(self.launch(model_id=model_id), path)
        self.post("models/remove", id=model_id, rev=1)
        self.assertEqual(self.launch(model_id=model_id), path)
        self.assertEqual(len(self.calls), 5)
        self.assertIsNone(self.get(path)["result"])

    def test_cancelled_provider_and_clock_rollback_cannot_leave_a_running_review(self):
        for mode in ("upstream_cancel", "rollback"):
            def interrupt(role, mode=mode):
                if mode == "upstream_cancel":
                    raise asyncio.CancelledError
                self.clock.return_value = "2025-01-20T01:00:00+00:00"
                return review_reply(role)

            self.reply = interrupt
            request = str(uuid4())
            path = self.launch(request_id=request)
            deadline = time.monotonic() + 3
            while self.app.state.reviews.active and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertFalse(self.app.state.reviews.active)
            if mode == "rollback":
                self.assertEqual(self.api.get("/api/" + path).status_code, 409)
            self.clock.return_value = "2025-01-20T02:00:00+00:00"
            self.assertEqual(self.get(path)["status"], "failed")
            self.assertEqual(self.post("reviews", **dict(self.start, request_id=request))["status"], "failed")
        self.assertEqual([r["status"] for r in self.get("reviews")], ["failed", "failed"])
        self.assertEqual(len(self.calls), 2)
        self.reply = review_reply
        self.wait(self.launch())

    def test_decision_is_bound_to_complete_result_and_context_survives_restart(self):
        path = self.launch()
        ready = self.wait(path)
        ref = {"kind": "review", "id": ready["id"]}
        self.post("sessions", 409, title="待确认", context=ref)
        decide = path + "/confirm"
        body = {"decision": "defer", "note": "缺少同业数据", "digest": ready["digest"], "authorized": True}
        for status, fields in [(400, {"authorized": False}), (409, {"digest": "0" * 64}),
                               (400, {"note": "密码：private-fixture"}), (422, {"result": {}}),
                               (422, {"decision": "buy"}), (422, {"note": " "})]:
            self.post(decide, status, **{**body, **fields})
        saved = self.post(decide, **body)
        self.assertEqual(saved["status"], "confirmed")
        self.assertEqual(self.post(decide, **body), saved)
        self.post(decide, 409, **dict(body, decision="retain"))
        self.post(path + "/cancel", 409)
        self.assertEqual(self.get("theses")["items"], [self.version])
        self.assertEqual(self.store.all("jobs"), [])
        self.assertEqual(self.store.all("paper"), [])
        session = self.post("sessions", title="讨论评审", context=ref)
        self.assertEqual(session["role"], "chat")
        before = context.prompt(self.store, session["context"], "复核")
        self.post("theses", **dict(self.thesis, previous_id=self.version["id"], title="新判断"))
        self.disconnect()
        self.connect()
        self.assertEqual(self.get(path), saved)
        self.assertEqual(context.prompt(self.store, session["context"], "复核"), before)
        self.assertIn("缺少同业数据", before)
        self.assertNotIn("新判断", before)
        self.assertNotIn(self.route, before)
        self.assertEqual(len(self.calls), 5)
        self.clock.return_value = "2025-01-20T01:59:59+00:00"
        self.assertEqual(self.get("reviews"), [])
        self.post("sessions", 409, title="时间回退", context=ref)
        self.clock.return_value = "2025-01-21T01:59:59+00:00"
        prior = self.store.get("reviews", ready["id"])
        self.store.put("reviews", ready["id"], dict(prior, title="不可信内容"), rev=prior["rev"])
        with self.assertRaises(ValueError):
            context.prompt(self.store, session["context"], "复核")
