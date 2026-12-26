"""Offline calendar, point-in-time evidence and immutable per-thesis briefs."""
import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from lab_case import ServiceCase

from equity_agent_lab.workbench import context
from equity_agent_lab.workbench.chat import Chat
from equity_agent_lab.workbench.store import Store

EVENTS = "/api/events"
BRIEFS = EVENTS + "/reports"


class EventTests(ServiceCase):
    def setUp(self):
        super().setUp()
        clock = patch("equity_agent_lab.workbench.store.now", return_value="2025-01-20T15:59:59+00:00")
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        watch = self.post("/api/watch", {"symbol": "600001", "reason": "新增产能",
                                            "invalid_if": "建设延期", "metrics": ["price"]})
        self.thesis = {"request_id": str(uuid4()), "title": "产能利用率", "hypothesis": "新增订单可以消化产能",
                       "invalid_if": "下季度订单减少", "review_on": "2025-01-22", "authorized": True,
                       "origin": {"kind": "watch", "id": watch["id"], "version": watch["rev"]},
                       "support": [{"text": "已签 3 份意向书", "date": "2025-01-17", "source": "合成合同"}],
                       "opposition": [{"text": "客户推迟验收", "date": "2025-01-18", "source": "合成访谈"}]}
        self.key = self.post("/api/theses", self.thesis)["id"]
        self.event = {"thesis_id": self.key, "kind": "support", "date": "2025-01-20", "text": "订单增加 20 份",
                      "source": "合成快报第 1 页", "authorized": True}
        self.plan = dict(self.event, kind="catalyst", date="2025-01-22", text="公布季度订单",
                         source="合成披露计划")

    def post(self, path, body):
        response = self.api.post(path, json=body)
        response.raise_for_status()
        return response.json()

    def calendar(self, **params):
        response = self.api.get(EVENTS, params=params)
        response.raise_for_status()
        return response.json()

    def save(self, **changes):
        result = self.post(EVENTS, dict(self.event, **changes))
        self.assertTrue(result["created"])
        return result["item"]

    def batch(self, *events, **changes):
        return {"thesis_id": self.key, "event_ids": [e["id"] for e in events], "authorized": True, **changes}

    def revise(self):
        return self.post("/api/theses", dict(self.thesis, request_id=str(uuid4()), previous_id=self.key,
                                             hypothesis="后续修订的论点"))["id"]

    def test_published_brief_keeps_its_evidence_after_removal(self):
        plan = self.save(**self.plan)
        outcome = self.save(kind="opposition", catalyst_id=plan["id"])
        report = self.post(BRIEFS, self.batch(plan, outcome))["report"]
        url = BRIEFS + "/" + report["id"]
        response = self.api.get(url)
        response.raise_for_status()
        edition = response.json()
        self.assertCountEqual([e["id"] for e in edition["events"]], [plan["id"], outcome["id"]])
        self.clock.return_value = "2025-01-22T05:00:00+00:00"
        self.post("/api/research/event/" + plan["id"] + "/delete", {"confirmed": True, "updated": plan["updated"]})
        self.assertEqual(self.calendar()["items"], [outcome])
        thesis = self.store.get("theses", self.key)
        self.post("/api/research/thesis/" + self.key + "/delete", {"confirmed": True, "updated": thesis["updated"]})
        self.assertEqual(self.calendar()["items"], [])
        self.assertCountEqual(self.calendar(as_of="2025-01-20")["items"], [plan, outcome])
        self.assertFalse(edition["thesis_removed"])
        self.assertEqual(self.api.get(url).json(), dict(edition, thesis_removed=True))

    def test_missing_prior_plan_cannot_reappear_in_a_new_brief_or_discussion(self):
        plan = self.save(**self.plan)
        self.post(BRIEFS, self.batch(plan))
        item = self.save(kind="opposition", catalyst_id=plan["id"])
        self.post("/api/research/event/" + plan["id"] + "/delete", {"confirmed": True, "updated": plan["updated"]})
        stale = self.batch(item, prior_plan_ids=[plan["id"]])
        self.assertEqual(self.api.post(BRIEFS, json=stale).status_code, 409)
        report = self.post(BRIEFS, self.batch(item, prior_plan_ids=[]))["report"]
        edition = self.api.get(BRIEFS + "/" + report["id"]).json()
        self.assertEqual(edition["prior_plans"], [])
        self.assertEqual(edition["events"], [item])

    def test_background_evidence_cannot_be_reposted_as_new_signal(self):
        evidence = {k: self.event[k] for k in ("text", "date", "source")}
        revised = self.post("/api/theses", dict(self.thesis, previous_id=self.key, request_id=str(uuid4()),
                                                context=[evidence]))
        reply = self.api.post(EVENTS, json=dict(self.event, thesis_id=revised["id"], source="转述同一材料"))
        self.assertEqual(reply.status_code, 409)
        self.assertFalse(self.store.all("events"))

    def test_local_token_and_explicit_consent_for_each_write(self):
        item = self.save()
        for path, body in [(EVENTS, self.plan), (BRIEFS, self.batch(item))]:
            for change in [{"authorized": False}, {"authorized": 1}, {"authorized": "true"},
                           {"id": "0" * 64}, {"updated": self.clock.return_value}, {"version": 2},
                           {"thesis_id": "0" * 64}]:
                with self.subTest(path=path, change=change):
                    response = self.api.post(path, json=dict(body, **change))
                    self.assertIn(response.status_code, (400, 409, 422))
            self.assertEqual(self.api.post(path, json=body, headers={"X-Lab-Token": ""}).status_code, 403)
        self.assertEqual(self.api.get(EVENTS, headers={"X-Lab-Token": ""}).status_code, 403)
        data = self.calendar()
        self.assertEqual(data["items"], [item])
        self.assertEqual(data["reports"], [])

    def test_invalid_dates_unsafe_text_and_raw_series_are_not_saved_or_echoed(self):
        before = self.store.path.read_bytes()
        for change in [{"text": " "}, {"source": ""}, {"text": "字" * 501}, {"source": "字" * 301},
                       {"kind": "pending"}, {"date": "2025-02-30"}, {"date": "20250120"},
                       {"kind": "catalyst", "date": "2025-01-19"}, {"date": "2025-01-21"},
                       {"text": "密码：private-fixture"}, {"source": "https://example.org/?token=private-fixture"},
                       {"text": '{"open":12,"close":15}'}, {"source": "日期,收盘价\n2025-01-20,11.50"}]:
            with self.subTest(change=change):
                response = self.api.post(EVENTS, json=dict(self.event, **change))
                self.assertIn(response.status_code, (400, 422))
                self.assertNotIn("private-fixture", response.text)
        for day in ("2025-01-21", "2025-02-30", "20250120"):
            self.assertIn(self.api.get(EVENTS, params={"as_of": day}).status_code, (400, 422))
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_normalized_duplicate_reuses_first_source_and_refuses_direction_or_link_changes(self):
        plan = self.save(**self.plan)
        first = self.save()
        copy = dict(self.event, text="  订单增加　２０   份  ", source="合成转载")
        self.assertEqual(self.post(EVENTS, copy), {"created": False, "item": first})
        for change in [{"kind": "opposition"}, {"catalyst_id": plan["id"]},
                       {"text": "已签 ３ 份意向书", "date": "2025-01-17"},
                       {"text": "客户推迟验收", "date": "2025-01-18"}]:
            self.assertEqual(self.api.post(EVENTS, json=dict(copy, **change)).status_code, 409)
        opposing = self.save(kind="opposition", text="已撤销部分订单")
        earlier = self.save(date="2025-01-19")
        self.assertCountEqual(self.calendar()["items"], [plan, first, opposing, earlier])

    def test_only_one_outcome_per_plan_on_the_same_version(self):
        plan = self.save(**self.plan)
        fact = self.save()
        second = self.revise()
        for change in [{"kind": "catalyst", "catalyst_id": plan["id"]}, {"kind": "neutral"},
                       {"catalyst_id": fact["id"]}, {"catalyst_id": "0" * 64},
                       {"thesis_id": second, "catalyst_id": plan["id"]}]:
            body = dict(self.event, text="提前披露", **change)
            self.assertIn(self.api.post(EVENTS, json=body).status_code, (400, 409, 422))
        result = dict(self.event, kind="neutral", catalyst_id=plan["id"], text="取消披露计划")
        closed = self.save(**result)
        self.assertEqual(self.post(EVENTS, result), {"created": False, "item": closed})
        self.assertEqual(self.api.post(EVENTS, json=dict(result, kind="support", text="提前披露")).status_code, 409)
        self.assertCountEqual(self.calendar()["items"], [plan, fact, closed])

    def test_history_uses_save_time_not_plan_date_or_backfilled_evidence_date(self):
        plan = self.save(**self.plan)
        first = self.post(BRIEFS, self.batch(plan))["report"]
        self.clock.return_value = "2025-01-20T16:00:00+00:00"
        late = self.save(kind="opposition", catalyst_id=plan["id"], date="2025-01-19", text="交付低于预期")
        second = self.post(BRIEFS, self.batch(late))["report"]
        version = self.revise()
        before = self.calendar(as_of="2025-01-19")
        for key in ("theses", "reports", "items"):
            self.assertEqual(before[key], [])
        prior = self.calendar(as_of="2025-01-20")
        self.assertEqual((prior["today"], prior["as_of"]), ("2025-01-21", "2025-01-20"))
        self.assertEqual([t["id"] for t in prior["theses"]], [self.key])
        self.assertEqual(prior["theses"][0]["review_on"], "2025-01-22")
        self.assertEqual(prior["items"], [plan])
        self.assertEqual(prior["reports"], [first])
        current = self.calendar()
        self.assertCountEqual([t["id"] for t in current["theses"]], [self.key, version])
        self.assertCountEqual(current["items"], [plan, late])
        self.assertCountEqual(current["reports"], [first, second])

    def test_brief_requires_the_exact_preview_and_versions_are_independent(self):
        item = self.save()
        version = self.revise()
        other = self.save(thesis_id=version)
        plan = self.save(**self.plan)
        self.assertNotEqual(item["id"], other["id"])
        for batch in [self.batch(), self.batch(item), self.batch(item, other, plan),
                      self.batch(item, plan, thesis_id=version)]:
            self.assertEqual(self.api.post(BRIEFS, json=batch).status_code, 409)
        self.assertEqual(self.api.post(BRIEFS, json=self.batch(item, item, plan)).status_code, 400)
        self.assertEqual(self.calendar()["reports"], [])
        first = self.post(BRIEFS, self.batch(item, plan))
        self.assertTrue(first["created"])
        self.assertCountEqual(first["report"]["event_ids"], [item["id"], plan["id"]])
        self.assertEqual(self.post(BRIEFS, self.batch(plan, item)), dict(first, created=False))
        negative = self.save(kind="opposition", text="订单取消")
        self.assertEqual(self.api.post(BRIEFS, json=self.batch(item, negative)).status_code, 409)
        second = self.post(BRIEFS, self.batch(negative))["report"]
        separate = self.post(BRIEFS, self.batch(other, thesis_id=version))["report"]
        self.assertEqual([r["version"] for r in (first["report"], second, separate)], [1, 2, 1])
        self.assertEqual(second["event_ids"], [negative["id"]])
        self.assertEqual(separate["event_ids"], [other["id"]])
        self.assertEqual(self.api.get("/api/reports").json(), [])

    def test_crossing_due_dates_and_lost_responses_do_not_create_another_brief(self):
        self.assertEqual(self.post(BRIEFS, self.batch()), {"created": False, "report": None})
        plan = self.save(**self.plan)
        first = self.post(BRIEFS, self.batch(plan))
        for day in ("2025-01-22", "2025-01-23"):
            self.clock.return_value = day + "T01:00:00+00:00"
            self.assertEqual(self.post(BRIEFS, self.batch()), {"created": False, "report": None})
            self.assertEqual(self.post(BRIEFS, self.batch(plan)), dict(first, created=False))
            self.assertEqual(self.post(EVENTS, self.plan), {"created": False, "item": plan})
            data = self.calendar()
            self.assertEqual(data["items"], [plan])
            self.assertEqual(data["reports"], [first["report"]])

    def test_shanghai_midnight_during_a_save_requires_reconfirmation(self):
        item = self.save()
        put = self.store.put
        before = self.clock.return_value

        def across_midnight(*args, **kwargs):
            self.clock.return_value = "2025-01-20T16:00:00+00:00"
            return put(*args, **kwargs)

        with patch.object(self.store, "put", side_effect=across_midnight):
            for path, body in [(EVENTS, dict(self.plan, date="2025-01-20")), (BRIEFS, self.batch(item))]:
                self.clock.return_value = before
                self.assertEqual(self.api.post(path, json=body).status_code, 409)
        data = self.calendar()
        self.assertEqual(data["items"], [item])
        self.assertEqual(data["reports"], [])

    def race(self, path, bodies):
        gate = Barrier(len(bodies), timeout=5)

        def submit(body):
            gate.wait()
            return self.api.post(path, json=body)

        with ThreadPoolExecutor(len(bodies)) as pool:
            return list(pool.map(submit, bodies))

    def test_concurrent_event_and_brief_retries_have_one_winner_and_identical_results(self):
        responses = self.race(EVENTS, [dict(self.event, source=f"合成转载 {i}") for i in range(4)])
        for response in responses:
            response.raise_for_status()
        item, = self.calendar()["items"]
        self.assertEqual(sum(r.json()["created"] for r in responses), 1)
        self.assertTrue(all(r.json()["item"] == item for r in responses))
        plan = self.save(**self.plan)
        responses = self.race(BRIEFS, [self.batch(plan, item), self.batch(item, plan)] * 2)
        for response in responses:
            response.raise_for_status()
        report, = self.calendar()["reports"]
        self.assertEqual(sum(r.json()["created"] for r in responses), 1)
        self.assertTrue(all(r.json()["report"] == report for r in responses))

    def test_competing_outcomes_cannot_both_close_a_plan(self):
        plan = self.save(**self.plan)
        responses = self.race(EVENTS, [dict(self.event, catalyst_id=plan["id"], kind=kind, text=text)
                                      for kind, text in (("opposition", "订单减少"), ("support", "订单增加"))])
        self.assertCountEqual([r.status_code for r in responses], [200, 409])
        winner, = [r.json()["item"] for r in responses if r.is_success]
        self.assertEqual(winner["catalyst_id"], plan["id"])
        self.assertCountEqual(self.calendar()["items"], [plan, winner])

    def test_clock_rollback_does_not_expose_later_events_through_retries_or_chat(self):
        self.clock.return_value = "2025-01-20T16:01:00+00:00"
        item = self.save()
        batch = self.batch(item)
        report = self.post(BRIEFS, batch)["report"]
        body = {"title": "订单复核", "context": {"kind": "brief", "id": report["id"]}}
        session = self.post("/api/sessions", body)
        self.clock.return_value = "2025-01-20T16:00:00+00:00"
        data = self.calendar()
        self.assertEqual(data["items"], [])
        self.assertEqual(data["reports"], [])
        for path, request in ((EVENTS, self.event), (BRIEFS, batch), ("/api/sessions", body)):
            response = self.api.post(path, json=request)
            self.assertIn(response.status_code, (400, 409))
            self.assertNotIn(item["text"], response.text)
        with self.assertRaises(ValueError):
            context.prompt(self.store, session["context"], "复核")

    def test_modified_source_cannot_enter_the_calendar_or_saved_brief_context(self):
        item = self.save()
        report = self.post(BRIEFS, self.batch(item))["report"]
        row = self.store.get("events", item["id"])
        row["source"] = "篡改后的来源"
        with closing(sqlite3.connect(self.store.path)) as conn, conn:
            conn.execute("UPDATE records SET body=? WHERE kind='events' AND id=?", (json.dumps(row), item["id"]))
        body = {"title": "订单复核", "context": {"kind": "brief", "id": report["id"]}}
        for response in (self.api.get(EVENTS), self.api.post("/api/sessions", json=body)):
            self.assertEqual(response.status_code, 400)
            self.assertNotIn(row["source"], response.text)
        self.assertEqual(self.store.all("sessions"), [])

    def test_discussion_rejects_another_valid_row_substituted_under_the_requested_id(self):
        # Both batches have the same thesis and timestamp. Their own digests still match.
        item = self.save()
        first = self.post(BRIEFS, self.batch(item))["report"]
        other = self.save(text="另一批次的资料")
        second = self.post(BRIEFS, self.batch(other))["report"]
        body = {"title": "订单复核", "context": {"kind": "brief", "id": first["id"]}}
        sql = "UPDATE records SET body=? WHERE kind=? AND id=?"
        for kind, target, donor in [("events", item, other), ("briefs", first, second)]:
            with self.subTest(kind=kind), closing(sqlite3.connect(self.store.path)) as conn:
                saved = self.store.get(kind, target["id"])
                swapped = self.store.get(kind, donor["id"])
                with conn:
                    conn.execute(sql, (json.dumps(swapped), kind, target["id"]))
                result = self.api.post("/api/sessions", json=body)
                with conn:
                    conn.execute(sql, (json.dumps(saved), kind, target["id"]))
                self.assertEqual(result.status_code, 400)
        self.assertEqual(self.store.all("sessions"), [])

    def test_restart_resolves_only_this_batch_its_plan_and_the_selected_thesis(self):
        plan = self.save(**self.plan)
        unrelated = self.save(text="无关联的上一期事项")
        self.post(BRIEFS, self.batch(plan, unrelated))
        outcome = self.save(catalyst_id=plan["id"])
        report = self.post(BRIEFS, self.batch(outcome))["report"]
        session = self.post("/api/sessions", {"title": "订单复核", "context": {"kind": "brief", "id": report["id"]}})
        self.assertEqual(session["role"], "chat")
        original = context.prompt(self.store, session["context"], "复核")
        later = self.save(kind="opposition", text="下一期出现退单")
        self.post(BRIEFS, self.batch(later))
        self.revise()
        captured = []

        async def capture(message, resume, emit, approve):
            captured.append(message)

        async def restart():
            chat = Chat(Store(self.root), capture)
            chat.send(session["id"], "after-restart", "复核")
            await chat.streams[session["id"]].task

        asyncio.run(restart())
        self.assertEqual(captured, [original])
        for visible in (self.thesis["hypothesis"], plan["text"], plan["date"], outcome["text"], outcome["source"]):
            self.assertIn(visible, original)
        for hidden in (self.thesis["support"][0]["text"], self.thesis["request_id"],
                       unrelated["text"], later["text"], "后续修订的论点"):
            self.assertNotIn(hidden, original)
