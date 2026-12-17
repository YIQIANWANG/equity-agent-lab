"""Offline checks for single-use, evidence-bound dashboard interpretation."""
import asyncio
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, ExitStack
from pathlib import Path
from threading import Barrier, Event
from unittest.mock import Mock, patch
from uuid import uuid4

from lab_case import TestClient, create_app
from equity_agent_lab.backtest.data import fingerprint
from equity_agent_lab.workbench import runtime


PATH = "/api/dashboard/interpret"


class DashboardAI(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        data = self.root / "data"
        data.mkdir()
        (data / "desktop-gpt.json").write_text(json.dumps(
            dict(id="gpt-fixture", contextWindow=8192, maxTokens=512)))
        (data / "models.json").write_text(json.dumps([
            dict(provider="fixture", model="offline", input_rate=1, output_rate=2)]))
        self.calls = []
        self.answer = dict(ref="S1", insight="样本期较短", question="能否补充其他市场阶段？")
        self.reply = json.dumps(dict(insights=[self.answer]))
        stack.enter_context(patch.object(runtime, "run", self.respond))
        self.addCleanup(self.disconnect)
        self.facts = [
            dict(ref="S1", id="a"*64, kind="lab", section="历史验证", label="实验室", title="策略 v2",
                 detail="合成样本外结果", updated="2025-01-06T12:00:00+08:00", synthetic=True, return_pct=.45),
            dict(ref="S2", id="b"*64, kind="paper", section="前向模拟", label="未结算", title="策略 v1",
                 detail="等待首次结算", updated="2025-01-06T13:00:00+08:00", return_pct=None),
        ]
        self.brief = dict(digest=fingerprint(self.facts), facts=self.facts)
        self.connect()
        self.gpt, self.model = [m["id"] for m in self.api.get("/api/models").json()["models"]]
        self.body = dict(digest=self.brief["digest"], model_id=self.model, request_id=str(uuid4()), authorized=True)

    def connect(self):
        self.app = create_app(self.root)
        self.api = TestClient(self.app, base_url="http://127.0.0.1")
        self.api.__enter__()
        self.api.headers["X-Lab-Token"] = self.api.get("/api/bootstrap").json()["token"]
        self.store = self.app.state.store
        self.read_brief = self.app.state.dashboard_ai.read_brief
        self.reader = self.app.state.dashboard_ai.read_brief = Mock(return_value=self.brief)

    def disconnect(self):
        self.api.__exit__(None, None, None)

    async def respond(self, prompt, resume, emit, approve, **options):
        self.calls.append((prompt, resume, options, await approve("extra tool")))
        emit("session", "private-resume")
        emit("usage", dict(input_tokens=100, output_tokens=50, extra="private-payload"))
        emit("delta", self.reply[:4])
        emit("delta", self.reply[4:])

    def post(self, status=200, **changes):
        result = self.api.post(PATH, json={**self.body, **changes})
        self.assertEqual(result.status_code, status, result.text)
        self.assertNotIn("private-", result.text)
        return result.json()

    def home(self):
        result = self.api.get("/api/dashboard")
        result.raise_for_status()
        self.assertNotIn("private-", result.text)
        return result.json()

    def test_only_approved_fields_are_sent_and_structured_result_survives_lost_response(self):
        self.assertEqual(self.home()["readings"], [])
        response = self.post()
        prompt, resume, options, allowed = self.calls[0]
        self.assertTrue(prompt.startswith("投研评审：首页解读\n"))
        self.assertEqual(json.loads(prompt.splitlines()[-1]), dict(facts=[
            {k: v for k, v in item.items() if k not in ("kind", "id")} for item in self.facts]))
        self.assertIsNone(resume)
        self.assertFalse(allowed)
        self.assertEqual(options["route"][:2], ("fixture", "offline"))
        self.assertTrue(options["review"])
        self.assertFalse(options["probe"])
        self.assertEqual(response["insights"], [self.answer])
        self.assertEqual(response["digest"], self.brief["digest"])
        usage = response["usage"]
        self.assertEqual((usage["role"], usage["status"], usage["cost_usd"]), ("dashboard", "done", .0002))
        self.assertEqual(self.api.get("/api/usage").json()["items"], [usage])
        self.assertEqual(self.store.all("sessions"), [])
        self.assertEqual(len(self.store.all("turns")), 1)
        reading = response["reading"]
        self.assertEqual(set(reading), {"id", "updated", "digest", "model", "provider", "model_id",
                                        "insights", "sources"})
        self.assertEqual((reading["model"], reading["provider"], reading["model_id"]),
                         ("offline", "fixture", self.model))
        self.assertEqual(reading["insights"], [self.answer])
        self.assertEqual(reading["digest"], self.brief["digest"])
        # Keep the complete preview's reference map, even if the model used only S1.
        self.assertEqual(reading["sources"], [
            {k: v for k, v in fact.items() if k not in ("detail", "return_pct")} for fact in self.facts])
        saved, = self.store.all("dashboard_readings")
        self.assertEqual(saved["sources"], reading["sources"])
        self.assertEqual(saved["insights"], [self.answer])
        self.assertEqual(saved["id"], reading["id"])
        for text in ("private-", self.body["request_id"], self.api.headers["X-Lab-Token"],
                     self.facts[0]["detail"], self.facts[1]["detail"], prompt.splitlines()[0]):
            self.assertNotIn(text.encode(), self.store.path.read_bytes())
        self.disconnect()
        self.connect()
        before = self.store.path.read_bytes()
        self.assertEqual(self.home()["readings"], [reading])
        self.assertEqual(self.home()["readings"], [reading])
        self.assertEqual(self.store.path.read_bytes(), before)
        self.post(409)
        self.post(409, model_id=self.gpt)
        self.assertEqual(len(self.calls), 1)
        new = self.post(model_id=self.gpt, request_id=str(uuid4()))["reading"]
        self.assertEqual(self.calls[-1][2]["gpt"]["id"], "gpt-fixture")
        self.assertEqual(new["model_id"], self.gpt)
        self.assertNotEqual(new["id"], reading["id"])
        self.assertEqual(self.home()["readings"], [new, reading])

    def test_live_dashboard_drifts_on_new_evidence_and_only_current_summaries_are_sent(self):
        self.app.state.dashboard_ai.read_brief = self.read_brief
        today = self.api.get("/api/theses").json()["today"]
        watch = self.api.post("/api/watch", json=dict(
            symbol="600001.SH", reason="不随材料发送", metrics=["price"], invalid_if="旧版条件")).json()
        thesis = self.api.post("/api/theses", json=dict(
            request_id=str(uuid4()), title="合同结构", hypothesis="收入可能更分散", review_on=today,
            origin=dict(kind="watch", id=watch["id"], version=1), invalid_if="主要客户收入占比上升",
            support=[], support_gap="需核实收入", opposition=[], opposition_gap="需核实合同", authorized=True)).json()
        prior = self.api.get("/api/dashboard").json()["brief"]
        self.api.post("/api/events", json=dict(
            thesis_id=thesis["id"], kind="opposition", text="主要客户占比上升", date=today,
            source="本地合成季报", authorized=True)).raise_for_status()
        self.post(409, digest=prior["digest"])
        self.assertEqual(self.calls, [])
        current = self.api.get("/api/dashboard").json()["brief"]
        reading = self.post(digest=current["digest"])["reading"]
        prompt = self.calls[0][0]
        self.assertNotIn("不随材料发送", prompt)
        self.assertNotIn(thesis["id"], prompt)
        sent = json.loads(prompt.splitlines()[-1])["facts"]
        self.assertEqual(sent, [{k: v for k, v in f.items() if k not in ("kind", "id")}
                                for f in current["facts"]])
        self.assertEqual({f["section"] for f in sent}, {"待复核论点", "风险线索"})
        self.disconnect()
        self.connect()
        same = self.home()
        self.assertEqual(same["brief"], current)
        self.assertEqual(same["readings"], [reading])
        self.api.post("/api/events", json=dict(
            thesis_id=thesis["id"], kind="opposition", text="新增反证", date=today,
            source="合成访谈摘要", authorized=True)).raise_for_status()
        changed = self.home()
        self.assertNotEqual(changed["brief"]["digest"], reading["digest"])
        self.assertEqual(changed["readings"], [reading])
        self.assertNotIn("新增反证", str(changed["readings"]))
        self.assertEqual(len(self.calls), 1)

    def test_consent_scope_and_drift_fail_before_dispatch(self):
        result = self.api.post(PATH, json=self.body, headers={"X-Lab-Token": "invalid"})
        self.assertEqual(result.status_code, 403)
        for extra in (dict(prompt="private-input"), dict(facts=[]), dict(authorized=1),
                      dict(model_id="invalid"), dict(request_id="x")):
            self.post(422, **extra)
        self.post(400, authorized=False)
        self.reader.assert_not_called()
        self.post(409, digest="0"*64)
        self.post(409, model_id="0"*32)
        self.reader.return_value = dict(self.brief, facts=[])
        self.post(400)
        self.reader.return_value = dict(self.brief, facts=[dict(self.facts[0], detail="密码：private-value")])
        self.post(400)
        self.reader.return_value = dict(self.brief, facts=[dict(self.facts[0], detail="~/.credentials.yaml")])
        self.post(400)
        for change in (dict(kind="unknown"), dict(id="../private-path"), dict(ref="S2"),
                       dict(updated="2025-01-06"), dict(synthetic=1)):
            self.reader.return_value = dict(self.brief, facts=[dict(self.facts[0], **change)])
            self.post(400)
        self.reader.side_effect = ValueError("private-data")
        self.post(400)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store.all("usage") + self.store.all("turns"), [])
        self.assertEqual(self.store.all("dashboard_readings"), [])

    def test_competing_posts_and_model_removal_while_running(self):
        started, release = Event(), Event()

        async def pause(*args, **kwargs):
            started.set()
            await asyncio.to_thread(release.wait, 5)
            await self.respond(*args, **kwargs)

        self.app.state.chat.run = pause
        self.api.post("/api/models/add", json=dict(
            rev=0, model="gpt-extra", contextWindow=4096, maxTokens=300)).raise_for_status()
        model = self.api.get("/api/models").json()["models"][-1]["id"]
        self.body["model_id"] = model
        with ThreadPoolExecutor(2) as pool:
            request = pool.submit(self.post)
            try:
                self.assertTrue(started.wait(3))
                self.post(409)
                self.post(409, request_id=str(uuid4()))
                removal = self.api.post("/api/models/remove", json=dict(rev=1, id=model))
                self.assertEqual(removal.status_code, 409)
                # A new homepage version while the model is running must not relink S1.
                replacement = [dict(self.facts[1], ref="S1")]
                self.reader.return_value = dict(digest=fingerprint(replacement), facts=replacement)
            finally:
                release.set()
            request.result()
        self.assertEqual(len(self.calls), 1)
        self.api.post("/api/models/remove", json=dict(rev=1, id=model)).raise_for_status()
        reading, = self.home()["readings"]
        self.assertEqual(reading["model_id"], model)
        self.assertEqual(reading["model"], "gpt-extra")
        self.assertEqual(reading["digest"], self.brief["digest"])
        self.assertEqual(reading["sources"][0]["id"], self.facts[0]["id"])

    def test_racing_retries_only_bill_once(self):
        gate = Barrier(8)

        def run(_):
            gate.wait(timeout=5)
            return self.api.post(PATH, json=self.body).status_code

        with ThreadPoolExecutor(8) as pool:
            self.assertCountEqual(pool.map(run, range(8)), [200] + [409]*7)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.store.all("usage")), 1)
        self.assertEqual(len(self.home()["readings"]), 1)

    def test_recent_twenty_readings_are_newest_first_and_not_reused_as_model_input(self):
        ordered = []
        for i in range(21):
            with patch("equity_agent_lab.workbench.store.now", return_value=f"2025-01-07T00:00:{i:02d}+00:00"):
                ordered.append(self.post(request_id=str(uuid4()))["reading"])
        self.assertEqual(self.home()["readings"], ordered[::-1][:20])
        self.assertEqual(len(self.calls), 21)
        self.assertEqual(len({prompt for prompt, *_ in self.calls}), 1)

    def test_modified_insight_and_broken_rows_are_skipped_without_replay_or_leaks(self):
        kept = self.post()["reading"]
        damaged = self.post(request_id=str(uuid4()))["reading"]
        broken = self.post(request_id=str(uuid4()))["reading"]
        forged = self.store.get("dashboard_readings", damaged["id"])
        forged["insights"][0]["insight"] = "private-forged"
        with closing(sqlite3.connect(self.store.path)) as conn, conn:
            conn.executemany("UPDATE records SET body=? WHERE kind='dashboard_readings' AND id=?",
                             [(json.dumps(forged), damaged["id"]), ("private-broken", broken["id"])])
        data = self.home()
        self.assertEqual(data["readings"], [kept])
        self.assertTrue(any("解读" in warning for warning in data["warnings"]))
        self.assertEqual(len(self.calls), 3)

    def test_failure_to_write_result_does_not_authorize_a_paid_retry(self):
        put = self.store.put

        def faulty(kind, *args, **kwargs):
            if kind == "dashboard_readings":
                raise sqlite3.OperationalError("private-storage-error")
            return put(kind, *args, **kwargs)

        with patch.object(self.store, "put", faulty):
            self.post(400)
        self.post(409)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.store.all("usage")), 1)
        self.assertEqual(self.home()["readings"], [])

    def test_reject_forged_citations_sensitive_output_and_duplicate_fields(self):
        bad = dict(self.answer, insight="private-output")
        cases = [[], [bad, bad], [dict(bad, ref="S3")], [dict(bad, question="见 S2")],
                 [dict(bad, insight="重复引用 Ｓ３")], [dict(bad, question=" ")], [dict(bad, question="a"*201)],
                 [dict(bad, question="密码：private-value")], [dict(bad, url="https://example.invalid")],
                 [dict(bad, question="见 https://example.invalid")], [dict(bad, question="1,2,3,4")],
                 [dict(bad, question="~/.credentials.yaml")]]
        replies = [json.dumps(dict(insights=items)) for items in cases]
        replies += ['{"insights":[],"insights":[' + json.dumps(bad) + ']}', "a"*16001]
        for reply in replies:
            self.reply = reply
            key = str(uuid4())
            self.post(400, request_id=key)
            self.post(409, request_id=key)
        self.assertEqual(len(self.calls), len(replies))
        self.assertEqual([r["status"] for r in self.store.all("usage")], ["error"]*len(replies))
        self.assertEqual(self.store.all("dashboard_readings"), [])

    def test_model_failures_or_interruptions_do_not_replay_or_expose_partial_output(self):
        async def fail(prompt, resume, emit, approve):
            emit("delta", "private-partial")
            emit("usage", dict(input_tokens=3))
            if case == "tool":
                emit("tool", "private-tool")
            raise failure

        self.app.state.chat.run = fail
        cases = [("provider", RuntimeError("private-message")), ("timeout", asyncio.TimeoutError()),
                 ("tool", AssertionError()), ("cancelled", asyncio.CancelledError())]
        for case, failure in cases:
            key = str(uuid4())
            self.post(400, request_id=key)
            self.post(409, request_id=key)
        usage = self.store.all("usage")
        self.assertCountEqual([r["status"] for r in usage], ["error"]*3 + ["cancelled"])
        self.assertTrue(all(r["input_tokens"] == 3 for r in usage))
        self.assertFalse(self.app.state.dashboard_ai.uses_model(self.model))
        self.assertNotIn("private-", str(self.store.all("turns") + usage))
        self.assertEqual(self.store.all("dashboard_readings"), [])
