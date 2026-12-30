"""Offline follow-up from a completed company turn and a real archive transaction."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from unittest.mock import patch

from lab_case import ServiceCase
from test_drafts import ANSWER, FACT

from equity_agent_lab.periodic.runner import dated_plan
from equity_agent_lab.research.plan import parse_plan
from equity_agent_lab.workbench import store


class Followup(ServiceCase):
    def setUp(self):
        super().setUp()
        clock = patch.object(store, "now", return_value="2025-02-03T06:30:00+00:00")
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.calls = 0
        self.chat = self.app.state.chat

        async def fixture(message, resume, emit, approve):
            self.calls += 1
            emit("evidence", {"symbol": "600001.SH", "rows": [{"state": "ok"}], "facts": [FACT]})
            emit("delta", ANSWER)

        self.chat.run = fixture
        self.key = self.post("/api/sessions", {"title": "合成跟踪"})["id"]
        self.path = "/api/sessions/" + self.key
        self.post(self.path + "/turns", {"request_id": "one", "message": "分析合成公司600001"})
        self.api.get(self.path + "/events").raise_for_status()
        self.task = self.api.get(self.path + "/task").json()["task"]
        self.base = {"task_id": self.task["id"], "epoch": 1}

    def post(self, path, body, expected=200):
        reply = self.api.post(path, json=body)
        self.assertEqual(reply.status_code, expected, reply.text)
        return reply.json()

    def archive(self, with_thesis=True):
        data = dict(self.base, digest=self.task["draft"]["digest"],
                    selected=["report", "thesis"] if with_thesis else ["report"],
                    edits={"review_on": "2025-02-04"} if with_thesis else {})
        preview = self.post(self.path + "/archive/preview", data)
        return self.post(self.path + "/archive/confirm",
                         dict(data, approval=preview["approval"], authorized=True))["saved"]

    def preview(self, action, code=200, **extra):
        return self.post(self.path + "/followup/preview", dict(self.base, action=action, **extra), code)

    def authorize(self, action, **extra):
        plan = self.preview(action, **extra)
        return dict(self.base, action=action, **extra, authorized=True, approval=plan["approval"])

    def confirm(self, body, code=200):
        return self.post(self.path + "/followup/confirm", body, code)

    def test_deleted_thesis_blocks_pending_and_new_followups_but_preserves_receipts(self):
        key = self.archive()["thesis"]
        paper = self.authorize("paper", strategy_id=self.ids[0])
        receipt = self.confirm(paper)
        watch = self.authorize("watch")
        job = self.authorize("job")
        self.post(f"/api/research/thesis/{key}/delete",
                  {"confirmed": True, "updated": self.store.get("theses", key)["updated"]})
        self.confirm(watch, 409)
        self.confirm(job, 409)
        self.preview("watch", 409)
        self.preview("job", 409)
        self.preview("paper", 409, strategy_id=self.ids[0])
        self.assertEqual(self.confirm(paper), receipt)
        self.confirm(dict(paper, approval=watch["approval"]), 409)
        self.assertFalse(self.store.all("watch"))
        self.assertFalse(self.store.all("jobs"))
        self.assertEqual(len(self.store.all("paper")), 1)
        self.assertEqual(len(self.store.all("followups")), 1)

    def test_watch_paper_job_confirm_independently_and_never_execute(self):
        saved = self.archive()
        watch = self.authorize("watch")
        paper = self.authorize("paper", strategy_id=self.ids[0])
        job = self.authorize("job")
        self.assertEqual(len({item["approval"] for item in (watch, paper, job)}), 3)
        for kind in ("watch", "paper", "jobs", "followups"):
            self.assertFalse(self.store.all(kind))
        self.confirm(dict(paper, approval=watch["approval"]), 409)
        self.confirm(dict(paper, strategy_id=self.ids[1]), 409)
        self.confirm(dict(job, at="17:30"), 409)
        self.confirm(dict(job, authorized=False), 400)
        self.confirm(dict(job, authorized=1), 422)
        with patch("equity_agent_lab.workbench.paper.online_history", side_effect=AssertionError):
            sim = self.confirm(paper)
        account = self.store.get("paper", sim["id"])
        self.assertEqual(account["start"], "2025-02-03")
        self.assertEqual(account["strategy_id"], self.ids[0])
        self.assertEqual(account["cash"], account["initial_cash"])
        self.assertEqual((account["shares"], account["curve"], account["as_of"]), (0, [], None))
        self.assertFalse(self.store.all("watch"))
        tracked = self.confirm(watch)
        self.assertEqual(self.store.get("watch", tracked["id"])["metrics"], ["price", "change_pct"])
        scheduled = self.confirm(job)
        row = self.store.get("jobs", scheduled["id"])
        self.assertEqual((row["enabled"], row["analyze"], row["model_id"]), (False, False, None))
        self.assertEqual(row["at"], "16:00")
        self.assertEqual(row["window_days"], 90)
        plan, factors, members = parse_plan(dated_plan(row["plan"], date(2025, 3, 7), 90))
        self.assertEqual(plan["universe"]["source"], saved["thesis"])
        self.assertEqual(plan["universe"]["known_on"], "2025-02-03")
        self.assertEqual(list(members), ["600001.SH"])
        self.assertEqual(factors, {"momentum_pct"})
        self.assertEqual((plan["lookback"], plan["top_n"]), (20, 1))
        self.assertFalse(self.store.all("runs"))
        self.assertEqual(self.calls, 1)
        for body, item in ((watch, tracked), (paper, sim), (job, scheduled)):
            self.assertEqual(self.confirm(body), item)
        self.assertEqual(len(self.store.all("followups")), 3)
        self.confirm(dict(job, at="17:30"), 409)

    def test_date_close_boundary_due_and_session_changes_invalidate_approval(self):
        self.archive()
        item = self.preview("watch")
        self.assertEqual((item["symbol"], item["review_on"], item["due"]), ("600001.SH", "2025-02-04", False))
        old = self.authorize("paper", strategy_id=self.ids[0])
        self.clock.return_value = "2025-02-03T07:30:00+00:00"
        self.confirm(old, 409)
        new = self.confirm(self.authorize("paper", strategy_id=self.ids[0]))
        self.assertEqual(self.store.get("paper", new["id"])["start"], "2025-02-04")
        before = self.authorize("job", at="15:30")
        self.clock.return_value = "2025-02-03T16:00:00+00:00"
        self.assertTrue(self.preview("watch")["due"])
        self.confirm(before, 409)
        now = self.authorize("watch")
        other = self.post("/api/sessions", {"title": "另一会话"})["id"]
        self.post(f"/api/sessions/{other}/followup/confirm", now, 409)
        self.chat.change_status(self.key, "archive", 1)
        self.confirm(now, 409)
        self.chat.change_status(self.key, "restore", 2)
        self.confirm(dict(now, epoch=3), 409)
        self.assertFalse(self.store.all("watch"))

    def test_concurrent_retries_are_single_and_tombstone_is_not_reactivated(self):
        self.archive()
        approval = self.authorize("watch")
        with ThreadPoolExecutor(4) as executor:
            results = list(executor.map(self.confirm, [approval] * 4))
        self.assertEqual(len({r["id"] for r in results}), 1)
        self.assertEqual(len(self.store.all("followups")), 1)
        target = results[0]["id"]
        self.assertEqual(self.preview("watch")["existing"], target)
        self.post("/api/watch/" + target + "/delete", {"rev": 1})
        self.confirm(approval, 409)
        self.assertTrue(self.store.get("watch", target)["deleted"])
        self.preview("watch", 409)

    def test_other_time_or_strategy_cannot_link_to_a_different_target(self):
        self.archive()
        job = self.confirm(self.authorize("job"))
        paper = self.confirm(self.authorize("paper", strategy_id=self.ids[0]))
        self.preview("job", 409, at="22:15")
        self.preview("paper", 409, strategy_id=self.ids[1])
        self.assertEqual(self.preview("job", at="16:00")["existing"], job["id"])
        self.assertEqual(self.preview("paper", strategy_id=self.ids[0])["existing"], paper["id"])
        self.assertEqual(len(self.store.all("paper")), 1)
        self.assertEqual(len(self.store.all("jobs")), 1)

    def test_existing_watch_and_receipt_failure_do_not_overwrite_or_partially_commit(self):
        self.archive()
        old = self.authorize("watch")
        prior = self.post("/api/watch", {"symbol": "600001.SH", "metrics": ["high"],
                                         "reason": "原有判断", "invalid_if": "不同条件"})
        self.confirm(old, 409)
        self.assertEqual(self.preview("watch")["existing"], prior["id"])
        self.assertEqual(self.store.get("watch", prior["id"]), prior)
        original = store.Store.put

        def fail(tx, kind, *args, **kwargs):
            if kind == "followups":
                raise sqlite3.OperationalError("synthetic")
            return original(tx, kind, *args, **kwargs)

        job = self.authorize("job", at="23:59")
        with patch.object(store.Store, "put", fail):
            self.confirm(job, 409)
        self.assertFalse(self.store.all("followups"))
        self.assertFalse(self.store.all("jobs"))
        self.confirm(job)
        self.assertEqual(len(self.store.all("jobs")), 1)

    def test_reject_unarchived_missing_thesis_or_bad_fields(self):
        self.preview("watch", 400)
        self.archive(with_thesis=False)
        self.preview("watch", 409)
        self.preview("watch", 422, strategy_id=self.ids[0])
        self.preview("watch", 422, symbol="600002.SH")
        self.preview("paper", 422)
        self.preview("paper", 422, strategy_id=self.ids[0], at="16:30")
        for at in ("15:29", "23:60", "24:00", "3:45"):
            self.preview("job", 422, at=at)
        self.preview("job", 422, analyze=True)
        self.preview("job", 422, enabled=True)
        self.assertFalse(self.store.all("followups"))
