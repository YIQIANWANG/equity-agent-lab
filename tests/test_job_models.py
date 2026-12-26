"""Offline M15 job routing through the real API, scheduler, store and usage meter."""
import json
import tempfile
import time
import unittest
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from threading import Event
from unittest.mock import patch

from job_fixture import sample_screen
from lab_case import TestClient, create_app
from validation_fixture import portfolio

from equity_agent_lab.market import SHANGHAI
from equity_agent_lab.workbench import dsh_home, jobs, runtime

BEFORE_CLOSE = datetime(2025, 1, 9, 14, tzinfo=SHANGHAI)


class JobModels(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(Path, "home", return_value=self.root))
        data = self.root / "data"
        data.mkdir()
        (data / "desktop-gpt.json").write_text(json.dumps(
            {"id": "gpt-offline", "contextWindow": 4096, "maxTokens": 512}))
        self.profiles = data / "models.json"
        self.profiles.write_text(json.dumps([
            {"provider": "fixture", "model": "research", "input_rate": 2, "output_rate": 4}]))

        self.calls = []
        self.fail_once = False
        stack.enter_context(patch.object(runtime, "run", self.respond))
        stack.enter_context(patch("socket.create_connection", side_effect=AssertionError("unexpected network")))
        stack.enter_context(patch.object(jobs, "clock", return_value=BEFORE_CLOSE))
        self.latest = stack.enter_context(patch.object(jobs.runner, "latest_close", return_value=BEFORE_CLOSE.date()))
        self.compute = stack.enter_context(patch.object(jobs.screening, "compute", side_effect=sample_screen))
        self.publish = stack.enter_context(patch.object(jobs.screening, "publish", wraps=jobs.screening.publish))
        self.server = stack.enter_context(ExitStack())
        self.start()
        self.body = {"name": "合成复核", "at": "16:00", "window_days": 30, "analyze": True,
                     "plan": portfolio()["plan"]}
        catalog = self.api.get("/api/models").json()
        self.pin = catalog["defaults"]["investment-assistant"]
        self.other = next(m["id"] for m in catalog["models"] if m["provider"] == "fixture")

    def start(self):
        self.app = create_app(self.root)
        self.api = self.server.enter_context(TestClient(self.app, base_url="http://127.0.0.1"))
        self.api.headers["X-Lab-Token"] = self.api.get("/api/bootstrap").json()["token"]

    async def respond(self, prompt, resume, emit, approve, *, route=None, gpt=None, probe=False, agent_id=None, pool=None):
        self.calls.append(route[:2] if route else ("openai", gpt["id"]))
        emit("usage", {"input_tokens": 120, "output_tokens": 20, "cost_usd": None})
        if self.fail_once:
            self.fail_once = False
            raise ValueError("private-provider-error")
        emit("delta", "合成复核完成")

    def post(self, url, expected=200, **body):
        reply = self.api.post("/api/" + url, json=body)
        self.assertEqual(reply.status_code, expected, reply.text)
        return reply.json()

    def create(self, expected=200, **changes):
        return self.post("jobs", expected, **{**self.body, **changes})

    def finish(self, key):
        for _ in range(200):
            row = next(r for r in self.api.get("/api/jobs/runs").json() if r["id"] == key)
            if row["status"] != "running":
                return row
            time.sleep(.01)
        self.fail("任务未完成")

    def test_strategy_default_explicit_override_and_invalid_options(self):
        original = self.api.get("/api/models").json()
        defaults = {**original["defaults"], "strategy-research": self.other}
        self.post("models/defaults", rev=original["rev"], defaults=defaults)
        self.post("models/defaults", 409, rev=original["rev"], defaults=original["defaults"])
        task = self.create()
        self.assertEqual(task["model_id"], self.other)
        self.assertEqual(self.create(at="17:00", model_id=self.pin)["model_id"], self.pin)
        self.create(400, analyze=False, model_id=self.other)
        self.create(422, analyze=False, provider="fixture")
        self.create(409, model_id="0" * 32)
        self.create(422, model_id="../untrusted")
        plain = self.create(at="18:00", analyze=False)
        self.post("jobs/" + plain["id"] + "/model", 409, rev=plain["rev"], model_id=self.pin)
        latest = self.api.get("/api/models").json()
        self.post("models/defaults", rev=latest["rev"], defaults=original["defaults"])
        self.assertEqual(self.app.state.store.get("jobs", task["id"])["model_id"], self.other)

    def test_disabled_idle_job_only_and_optimistic_revision(self):
        task = self.create()
        path = "jobs/" + task["id"]
        enabled = self.post(path + "/toggle", rev=task["rev"], enabled=True)
        self.post(path + "/model", 409, rev=enabled["rev"], model_id=self.other)
        stopped = self.post(path + "/toggle", rev=enabled["rev"], enabled=False)
        self.post(path + "/model", 409, rev=task["rev"], model_id=self.other)
        waiting, release = Event(), Event()

        def hold(*args):
            waiting.set()
            if not release.wait(5):
                raise AssertionError("未释放任务")
            return sample_screen(*args)

        self.compute.side_effect = hold
        run = self.post(path + "/run", request_id="hold", rev=stopped["rev"])
        try:
            self.assertTrue(waiting.wait(3))
            self.post(path + "/model", 409, rev=stopped["rev"], model_id=self.other)
        finally:
            release.set()
        self.assertEqual(self.finish(run["id"])["status"], "succeeded")
        changed = self.post(path + "/model", rev=stopped["rev"], model_id=self.other)
        self.assertEqual(changed["model_id"], self.other)
        self.assertFalse(changed["enabled"])

    def test_manual_request_requires_current_positive_revision_after_model_change(self):
        task = self.create(model_id=self.pin)
        path = "jobs/" + task["id"]
        changed = self.post(path + "/model", rev=task["rev"], model_id=self.other)
        for fields in ({}, {"rev": None}, {"rev": 0}, {"rev": "2"}, {"rev": True}):
            self.post(path + "/run", 422, request_id="once", **fields)
        self.post(path + "/run", 409, request_id="once", rev=task["rev"])
        self.assertEqual(self.api.get("/api/jobs/runs").json(), [])
        self.assertEqual(self.calls, [])
        self.latest.assert_not_called()
        self.compute.assert_not_called()
        launch = self.post(path + "/run", request_id="once", rev=changed["rev"])
        done = self.finish(launch["id"])
        self.assertEqual((done["status"], done["model_id"]), ("succeeded", self.other))
        self.assertEqual(self.post(path + "/run", request_id="once", rev=changed["rev"]), done)
        self.assertEqual(self.calls, [("fixture", "research")])

    def test_retry_preserves_failed_route_and_usage_new_run_picks_changed_model(self):
        task = self.create(model_id=self.other)
        path = "jobs/" + task["id"]
        self.fail_once = True
        failed = self.finish(self.post(path + "/run", request_id="first", rev=task["rev"])["id"])
        self.assertEqual(failed["status"], "failed")
        self.assertNotIn("private-provider-error", str(failed))
        rebound = self.post(path + "/model", rev=task["rev"], model_id=self.pin)
        self.server.close()
        old = dsh_home.legacy_home()
        (old / "sessions").mkdir(parents=True)
        (old / "sessions/fixture").touch()
        dsh_home.migrate(self.root, "copy")
        dsh_home.migrate(self.root, "retire")
        self.start()
        self.assertEqual(self.app.state.chat.catalog.resolve(self.other).home, self.root / "data/dsh-home")
        retry = "jobs/runs/" + failed["id"] + "/retry"
        self.post(retry, rev=failed["rev"])
        self.post(retry, 409, rev=failed["rev"])
        done = self.finish(failed["id"])
        self.assertEqual((done["status"], done["model_id"]), ("succeeded", self.other))
        self.assertEqual(done["session_id"], failed["session_id"])
        self.compute.assert_called_once()
        self.publish.assert_called_once()
        self.assertEqual(self.post(path + "/run", request_id="first", rev=task["rev"])["id"], done["id"])
        self.post(path + "/run", 409, request_id="stale", rev=task["rev"])
        self.assertEqual(len(self.api.get("/api/jobs/runs").json()), 1)
        fresh = self.finish(self.post(path + "/run", request_id="new", rev=rebound["rev"])["id"])
        self.assertEqual((fresh["status"], fresh["model_id"]), ("succeeded", self.pin))
        self.assertNotEqual(fresh["session_id"], done["session_id"])
        self.assertEqual(self.calls, [("fixture", "research")] * 2 + [("openai", "gpt-offline")])
        usage = self.api.get("/api/usage").json()["items"]
        self.assertCountEqual([(u["role"], u["provider"], u["model"], u["status"]) for u in usage],
                              [("job", p, m, s) for (p, m), s in zip(self.calls, ["error", "done", "done"])])
        for item in usage:
            self.assertEqual((item["input_tokens"], item["output_tokens"]), (120, 20))
            self.assertEqual(item["estimated"], item["provider"] == "fixture")
            self.assertEqual(item["cost_usd"], 0.00032 if item["estimated"] else None)

    def _retry_hidden_session(self, action):
        task = self.create(model_id=self.other)
        path = "jobs/" + task["id"]
        self.fail_once = True
        failed = self.finish(self.post(path + "/run", request_id="first", rev=task["rev"])["id"])
        self.assertEqual(failed["status"], "failed")
        sid = failed["session_id"]
        self.post("sessions/" + sid + "/status", action=action, epoch=1)
        self.post(path + "/model", rev=task["rev"], model_id=self.pin)
        store = self.app.state.store
        hidden = store.get("sessions", sid)
        self.assertEqual(len(store.all("sessions")), 1)
        self.assertIsNone(self.finish(failed["id"])["session_id"])
        retry = "jobs/runs/" + failed["id"] + "/retry"
        self.post(retry, rev=failed["rev"])
        self.post(retry, 409, rev=failed["rev"])
        done = self.finish(failed["id"])
        self.assertEqual((done["status"], done["attempt"]), ("succeeded", 2))
        self.assertEqual(len(store.all("sessions")), 2)
        self.assertEqual(store.get("sessions", sid), hidden)
        self.assertNotEqual(done["session_id"], sid)
        self.assertEqual(done["result_id"], failed["result_id"])
        fresh = store.get("sessions", done["session_id"])
        self.assertEqual((fresh["model_id"], fresh["role"], fresh["context"]["id"]),
                         (self.other, "job", failed["result_id"]))
        self.assertEqual(self.calls, [("fixture", "research")] * 2)
        self.compute.assert_called_once()
        self.publish.assert_called_once()

    def test_retry_archived_session_keeps_archive_and_uses_original_result(self):
        self._retry_hidden_session("archive")

    def test_retry_deleted_session_does_not_revive_it(self):
        self._retry_hidden_session("delete")

    def test_retry_does_not_replace_an_active_or_desktop_session(self):
        task = self.create(model_id=self.other)
        self.fail_once = True
        failed = self.finish(self.post("jobs/" + task["id"] + "/run", request_id="first", rev=task["rev"])["id"])
        retry = "jobs/runs/" + failed["id"] + "/retry"
        sid = failed["session_id"]
        chat = self.app.state.chat
        self.api.portal.call(chat.transfer, sid, "desktop", 1)
        self.post(retry, 409, rev=failed["rev"])
        self.api.portal.call(chat.transfer, sid, "web", 2)
        stream = self.api.portal.call(chat.session, sid)
        stream.active = "user-turn"
        try:
            self.post(retry, 409, rev=failed["rev"])
        finally:
            stream.active = None
        self.assertEqual(self.finish(failed["id"]), failed)
        self.assertEqual(len(self.app.state.store.all("sessions")), 1)
        self.assertEqual(self.calls, [("fixture", "research")])
        self.post(retry, rev=failed["rev"])
        self.assertEqual(self.finish(failed["id"])["session_id"], sid)

    def _retry_during_model_removal(self, fail):
        rev = self.post("models/add", model="gpt-retry", contextWindow=4096, maxTokens=512, rev=0)["rev"]
        key = next(m["id"] for m in self.api.get("/api/models").json()["models"] if m["source"] == "user")
        task = self.create(model_id=key)
        path = "jobs/" + task["id"]
        self.compute.side_effect = ValueError("screen failed")
        failed = self.finish(self.post(path + "/run", request_id="first", rev=task["rev"])["id"])
        self.post(path + "/model", rev=task["rev"], model_id=self.pin)
        waiting, release = Event(), Event()

        def hold(*args):
            waiting.set()
            if not release.wait(5):
                raise AssertionError("未释放任务")
            return sample_screen(*args)

        self.compute.side_effect = hold
        self.fail_once = fail
        retry = "jobs/runs/" + failed["id"] + "/retry"
        self.post(retry, rev=failed["rev"])
        try:
            self.assertTrue(waiting.wait(3))
            self.post("models/remove", 409, id=key, rev=rev)
        finally:
            release.set()
        done = self.finish(failed["id"])
        self.assertEqual(done["status"], "failed" if fail else "succeeded")
        self.assertEqual(self.calls, [("openai", "gpt-retry")])
        self.post("models/remove", id=key, rev=rev)
        if fail:
            self.post(retry, 409, rev=done["rev"])
            self.assertEqual(self.finish(failed["id"]), done)
            self.assertEqual(len(self.calls), 1)

    def test_retry_protects_old_model_until_success(self):
        self._retry_during_model_removal(False)

    def test_retry_releases_old_model_on_failure_and_refuses_removed_route(self):
        self._retry_during_model_removal(True)

    def test_retry_before_first_session_preserves_original_route(self):
        task = self.create(model_id=self.other)
        path = "jobs/" + task["id"]
        self.compute.side_effect = ValueError("screen failed")
        failed = self.finish(self.post(path + "/run", request_id="first", rev=task["rev"])["id"])
        self.assertIsNone(failed["session_id"])
        self.post(path + "/model", rev=task["rev"], model_id=self.pin)
        self.compute.side_effect = sample_screen
        self.post("jobs/runs/" + failed["id"] + "/retry", rev=failed["rev"])
        self.assertEqual(self.finish(failed["id"])["status"], "succeeded")
        self.assertEqual(self.calls, [("fixture", "research")])

    def test_missing_route_after_restart_stops_before_io_without_killing_timer(self):
        task = self.create(model_id=self.other)
        path = "jobs/" + task["id"]
        enabled = self.post(path + "/toggle", rev=task["rev"], enabled=True)
        self.server.close()
        self.profiles.write_text("[]")
        self.start()
        scheduler = self.app.state.scheduler
        self.api.portal.call(scheduler.tick, BEFORE_CLOSE.replace(hour=17))
        scheduled, = self.api.get("/api/jobs/runs").json()
        manual = self.post(path + "/run", request_id="manual", rev=enabled["rev"])
        for row in (scheduled, manual):
            failed = self.finish(row["id"])
            self.assertEqual(failed["status"], "failed")
            self.assertIn("模型", failed["error"])
            self.assertIsNone(failed["result_id"])
        self.assertFalse(scheduler.timer.done())
        self.latest.assert_not_called()
        self.compute.assert_not_called()
        self.publish.assert_not_called()
        self.assertFalse((self.root / "data/results").exists())
        self.assertEqual(self.calls, [])

    def test_legacy_unbound_job_requires_explicit_rebinding_and_new_run(self):
        # A pre-M15 task has no model_id, even though the new process has a valid default.
        task = self.app.state.store.put("jobs", "legacy", dict(self.body, enabled=False, enabled_from=None))
        self.post("jobs/legacy/toggle", 409, rev=task["rev"], enabled=True)
        failed = self.finish(self.post("jobs/legacy/run", request_id="original", rev=task["rev"])["id"])
        self.assertEqual(failed["status"], "failed")
        changed = self.post("jobs/legacy/model", rev=task["rev"], model_id=self.other)
        self.post("jobs/runs/" + failed["id"] + "/retry", rev=failed["rev"])
        self.assertEqual(self.finish(failed["id"])["status"], "failed")
        self.latest.assert_not_called()
        self.compute.assert_not_called()
        self.publish.assert_not_called()
        self.assertEqual(self.calls, [])
        fresh = self.finish(self.post("jobs/legacy/run", request_id="rebound", rev=changed["rev"])["id"])
        self.assertEqual(fresh["status"], "succeeded")
        self.assertEqual(self.calls, [("fixture", "research")])
