"""Deletion through the authenticated workbench API, using only isolated fixtures."""
import asyncio
import json
from datetime import datetime, timedelta
from threading import Event
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab.market import SHANGHAI
from equity_agent_lab.workbench import models, reports, viewpoints
from equity_agent_lab.workbench.store import Conflict, Store


class ResearchRemovals(ServiceCase):
    def setUp(self):
        super().setUp()
        self.service = self.app.state.viewpoints
        catalog = self.app.state.chat.catalog
        catalog._register(models.FileModel(provider="synthetic", model="review"), "file")
        catalog.defaults["investment-assistant"] = next(iter(catalog.routes))
        self.now = datetime.now(SHANGHAI)
        self.today = self.now.date().isoformat()
        self.due = (self.now.date() + timedelta(days=8)).isoformat()
        self.doc = reports.create_document(
            self.store, request_id="demo", title="合成文档", excerpt="收入增长", summary="收入增长",
            source="合成", evidence_date=self.today, symbol="600519.SH")
        self.grant = {"report_id": self.doc["id"], "request_id": "grant", "authorized": True, "symbol": "600519.SH"}
        self.panel = {"rule": {"kind": "ma", "period": 20, "direction": "up", "trigger_by": self.due, "horizon": 2}}
        self.closed = {"done": True, "due_on": self.due, "status": "到期未触发", "reason": "完整核验"}

    def post(self, path, body, expected=200):
        result = self.api.post("/api/" + path, json=body)
        self.assertEqual(result.status_code, expected, result.text)
        return result.json()

    def get(self, path):
        return self.api.get("/api/" + path).raise_for_status().json()

    def remove(self, kind, item, expected=200):
        result = self.post(f"research/{kind}/{item['id']}/delete",
                           {"confirmed": True, "updated": item["updated"]}, expected)
        if expected == 200:
            self.assertEqual(result, {"removed": True})

    def calendars(self, *rows, stock_only=()):
        for scope in ("all", "stock", "research"):
            expected = rows if scope == "research" else (*rows, *stock_only)
            actual = self.get("calendar?scope=" + scope)["items"]
            self.assertCountEqual([(r["id"], r["updated"]) for r in actual],
                                  [(r["id"], r["updated"]) for r in expected], scope)

    def finish(self, key):
        async def wait():
            task = self.service.active.get(key)
            if task:
                await asyncio.wait_for(task, 5)

        self.api.portal.call(wait)
        row = self.store.get("viewpoints", key)
        self.assertEqual(row["status"], "ready")
        return row

    def ready(self):
        with patch.object(viewpoints.opinions, "review", return_value=self.panel):
            return self.finish(self.post("viewpoints", self.grant)["id"])

    def test_delete_one_viewpoint_removes_only_its_deadline_and_blocks_replay(self):
        item = self.ready()
        with patch.object(viewpoints.opinions, "review", return_value=self.panel) as panel:
            sibling = self.finish(self.post("viewpoints", dict(self.grant, request_id="another"))["id"])
            deadlines = {r["source_id"]: r for r in self.store.all("deadlines")}
            self.calendars(*deadlines.values())
            self.remove("viewpoint", item)
            self.remove("viewpoint", item, 409)
            self.post("viewpoints", self.grant, 409)
            self.post(f"viewpoints/{item['id']}/retry",
                      {"authorized": True, "rev": item["rev"], "request_id": "deleted-retry"}, 409)
            self.assertEqual(panel.await_count, 1)
        self.calendars(deadlines[sibling["id"]])
        self.assertEqual(self.get("viewpoints"), [sibling])
        self.assertEqual(reports.get_active_report(self.store, self.doc["id"]), self.doc)

    def test_delete_rejects_active_review_and_check_and_stale_viewpoint(self):
        gate = self.api.portal.call(asyncio.Event)

        async def pending(*args, **kwargs):
            await gate.wait()
            return self.panel

        with patch.object(viewpoints.opinions, "review", side_effect=pending):
            job = self.post("viewpoints", self.grant)
            try:
                self.remove("viewpoint", job, 409)
            finally:
                self.api.portal.call(gate.set)
            ready = self.finish(job["id"])

        entered, release = Event(), Event()

        def evaluate(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(5))
            return self.closed

        with patch.object(viewpoints.verdict, "evaluate", side_effect=evaluate):
            checking = self.api.portal.start_task_soon(self.service.check, job["id"], self.now)
            try:
                self.assertTrue(entered.wait(5))
                self.remove("viewpoint", ready, 409)
            finally:
                release.set()
            reviewed = checking.result(5)
        self.remove("viewpoint", ready, 409)
        self.assertEqual(self.get("viewpoints"), [reviewed])
        self.remove("viewpoint", reviewed)

    def reviewed(self, name):
        async def respond(prompt, resume, emit, approve):
            data = {"quote": "收入增长", "opinion": name}
            if "报告五方/risk" in prompt:
                data.update(**self.panel, hypothesis="营收稳定", support=["收入增长"],
                            opposition=["利润下滑"], invalid_if="收入下降")
            emit("delta", json.dumps(data, ensure_ascii=False))

        with patch.object(self.app.state.chat, "run", respond):
            return self.finish(self.post("viewpoints", dict(self.grant, request_id=name))["id"])

    def test_delete_purges_only_its_steps_then_report_can_be_removed(self):
        first = self.reviewed("first")
        second = self.reviewed("second")
        self.assertEqual(len(self.store.all("opinion_steps")), 10)
        self.remove("viewpoint", first)
        self.assertEqual([r["data"]["opinion"] for r in self.store.all("opinion_steps")], ["second"] * 5)
        self.assertEqual(self.store.get("viewpoints", second["id"]), second)
        self.remove("viewpoint", second)
        key = self.doc["id"]
        self.post(f"reports/{key}/status", {"deleted": True})
        plan = self.post("reports/trash/preview", {"ids": [key]})
        result = self.post("reports/trash/purge", {"ids": [key], "approval": plan["approval"], "confirmed": True})
        self.assertEqual(result["removed"], 1)
        for kind in ("reports", "viewpoints", "deadlines", "opinion_steps"):
            self.assertEqual(self.store.all(kind), [])
        self.assertEqual(len(self.store.all("deleted_viewpoints")), 2)

    def test_startup_only_cleans_deleted_legacy_steps(self):
        removed = self.reviewed("retired")
        kept = self.reviewed("kept")
        # Simulate pre-upgrade deletion, and a contradictory marker for a live record.
        with self.store.atomic() as tx:
            tx.erase("viewpoints", removed["id"], removed["rev"])
            tx.put("deleted_viewpoints", removed["id"], {})
            tx.put("deleted_viewpoints", kept["id"], {})
            tx.put("opinion_steps", "unrelated", {"data": {"opinion": "other"}})
        for _ in range(2):
            self.api.portal.call(self.service.close)
            self.api.portal.call(self.service.start)
            self.assertCountEqual([r["data"]["opinion"] for r in self.store.all("opinion_steps")],
                                  ["kept"] * 5 + ["other"])
            self.assertEqual(self.store.get("viewpoints", kept["id"]), kept)

    def test_failed_delete_rolls_back_viewpoint_and_deadline(self):
        item = self.reviewed("first")
        before = self.store.all("opinion_steps")
        self.assertEqual(len(before), 5)
        reminder, = self.store.all("deadlines")
        original = Store.put

        def fail(tx, kind, *args, **kwargs):
            if kind == "deleted_viewpoints":
                self.assertEqual(tx.all("opinion_steps"), [])
                self.assertIsNone(tx.find("viewpoints", item["id"]))
                self.assertIsNone(tx.find("deadlines", reminder["id"]))
                raise Conflict("模拟标记写入失败")
            return original(tx, kind, *args, **kwargs)

        with patch.object(Store, "put", fail):
            self.remove("viewpoint", item, 409)
        self.calendars(reminder)
        self.assertEqual(self.store.all("opinion_steps"), before)
        self.assertEqual(self.get("viewpoints"), [item])
        self.remove("viewpoint", item)

    def test_dismiss_reminder_does_not_stop_checks_or_recreate_deadline(self):
        item = self.ready()
        reminder, = self.store.all("deadlines")
        self.remove("deadline", reminder)
        with patch.object(viewpoints.verdict, "evaluate", return_value=self.closed) as evaluate:
            self.api.portal.call(self.service.tick, self.now + timedelta(days=10))
            evaluate.assert_called_once()
        self.assertEqual(self.get("viewpoints")[0]["verdict"], self.closed)
        self.calendars()
        self.remove("viewpoint", self.store.get("viewpoints", item["id"]))

    def test_stock_observation_requires_authorization_confirmation_and_current_revision(self):
        body = {"report_id": self.doc["id"], "due_on": self.due, "condition": "站上均线"}
        item = self.post("analysis/observe", body)
        path = f"research/deadline/{item['id']}/delete"
        payload = {"confirmed": True, "updated": item["updated"]}
        self.assertEqual(self.api.post("/api/" + path, json=payload, headers={"X-Lab-Token": ""}).status_code, 403)
        self.post(path, {"updated": item["updated"]}, 422)
        self.post(path, dict(payload, confirmed=1), 422)
        self.post(path, dict(payload, confirmed=False), 400)
        self.post(path, dict(payload, updated="old"), 409)
        self.post(path.replace("/deadline/", "/reports/"), payload, 422)
        self.calendars(stock_only=[item])
        self.remove("deadline", item)
        self.calendars()
        self.assertEqual(reports.get_active_report(self.store, self.doc["id"]), self.doc)
        renewed = self.post("analysis/observe", body)
        self.post(path, payload, 409)
        self.calendars(stock_only=[renewed])

    def thesis(self):
        watch = self.post("watch", {"symbol": "600001", "reason": "合成", "metrics": ["price"], "invalid_if": "下跌"})
        return {"request_id": "series", "title": "订单", "hypothesis": "增长", "invalid_if": "下跌",
                "origin": {"kind": "watch", "id": watch["id"], "version": watch["rev"]}, "review_on": self.due,
                "support": [], "opposition": [], "support_gap": "无", "opposition_gap": "无", "authorized": True}

    def event(self, thesis):
        return {"thesis_id": thesis["id"], "kind": "catalyst", "date": self.due, "text": "公布收入",
                "source": "合成", "authorized": True}

    def test_retired_thesis_releases_only_its_own_report_reference(self):
        key = self.doc["id"]
        item = self.ready()
        origin = {"kind": "report", "id": key, "version": self.doc["version"]}
        thesis = self.post("theses", dict(self.thesis(), origin=origin))
        self.post("reports/" + key + "/status", {"deleted": True})

        def protected():
            return key in self.post("reports/trash/preview", {"ids": [key]})["blocked"]

        self.assertTrue(protected())
        self.remove("thesis", thesis)
        self.assertTrue(protected())
        self.remove("viewpoint", item)
        self.assertFalse(protected())
        self.assertIsNotNone(self.store.find("reports", key))

    def test_current_dashboard_removes_only_the_dismissed_sources(self):
        thesis = self.post("theses", dict(self.thesis(), review_on=self.today))
        fact = self.post("events", dict(self.event(thesis), kind="opposition", date=self.today))["item"]

        def cards(name):
            return {row["id"] for row in self.get("dashboard")[name]}

        self.assertIn(thesis["id"], cards("due"))
        self.assertIn(fact["id"], cards("risks"))
        self.remove("review", thesis)
        self.assertNotIn(thesis["id"], cards("due"))
        self.assertIn(fact["id"], cards("risks"))
        self.remove("event", fact)
        self.assertNotIn(fact["id"], cards("risks") | cards("changes"))
        self.assertIn(thesis["id"], cards("changes"))
        self.remove("thesis", thesis)
        self.assertNotIn(thesis["id"], cards("changes"))

    def test_only_latest_thesis_can_retire_series_and_its_events(self):
        body = self.thesis()
        first = self.post("theses", body)
        self.post("events", self.event(first))
        last = self.post("theses", dict(body, previous_id=first["id"], title="修订"))
        self.post("events", self.event(last))
        other = self.post("theses", dict(body, request_id="sibling"))
        self.remove("thesis", first, 409)
        self.assertEqual(len(self.get("events")["items"]), 2)
        self.remove("thesis", last)
        self.post("theses", body, 409)
        self.post("theses", dict(body, previous_id=last["id"]), 409)
        self.post("events", dict(self.event(first), text="新事件"), 409)
        self.assertEqual(self.get("theses")["items"], [other])
        self.assertEqual([t["id"] for t in self.get("events")["theses"]], [other["id"]])
        self.assertEqual(self.get("events")["items"], [])
        self.calendars(other)

    def test_remove_single_event_or_review_preserves_thesis_and_other_events(self):
        body = self.thesis()
        thesis = self.post("theses", body)
        plan = self.event(thesis)
        event = self.post("events", plan)["item"]
        evidence = self.post("events", dict(plan, kind="support", text="销量回升", date=self.today))["item"]
        self.calendars(thesis, event, evidence)
        self.remove("event", event)
        self.post("events", plan, 409)
        self.assertEqual(self.get("events")["items"], [evidence])
        self.calendars(thesis, evidence)
        self.remove("review", thesis)
        self.calendars(evidence)
        self.assertTrue(self.get("events")["theses"][0]["reminder_deleted"])
        self.assertEqual(self.get("theses")["items"], [thesis])
        revision = self.post("theses", dict(body, previous_id=thesis["id"], title="更新"))
        self.calendars(revision)

    def test_deleting_evidence_reopens_only_the_linked_plan(self):
        thesis = self.post("theses", self.thesis())
        plan = self.event(thesis)
        catalyst = self.post("events", plan)["item"]
        fact = dict(plan, kind="neutral", catalyst_id=catalyst["id"], date=self.today, text="无明显变化")
        recorded = self.post("events", fact)["item"]

        def status():
            return next(r["status"] for r in self.get("calendar")["items"] if r["id"] == catalyst["id"])

        self.assertEqual(status(), "done")
        self.remove("event", recorded)
        self.assertEqual(status(), "future")
        self.post("events", fact, 409)
        replacement = self.post("events", dict(fact, text="修订核验结论"))["item"]
        self.assertEqual(status(), "done")
        self.calendars(thesis, catalyst, replacement)

    def test_manual_removals_preserve_views_before_the_deletion_day(self):
        with patch("equity_agent_lab.workbench.store.now", return_value=self.now.isoformat()) as clock:
            thesis = self.post("theses", self.thesis())
            event = self.post("events", self.event(thesis))["item"]
            clock.return_value = (self.now + timedelta(days=1)).isoformat()
            self.remove("review", thesis)
            self.remove("event", event)
            self.remove("thesis", thesis)
            self.calendars()
            self.assertEqual(self.get("events")["theses"], [])
            self.assertEqual(self.get("theses?as_of=" + self.today)["items"], [thesis])
            original = self.get("events?as_of=" + self.today)
            self.assertEqual(original["items"], [event])
            self.assertNotIn("reminder_deleted", original["theses"][0])
