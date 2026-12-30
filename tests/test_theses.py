"""Offline checks for explicit, versioned research decisions and point-in-time replay."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from lab_case import ServiceCase

from equity_agent_lab.workbench import context


class ThesisTests(ServiceCase):
    def setUp(self):
        super().setUp()
        clock = patch("equity_agent_lab.workbench.store.now", return_value="2025-01-20T15:59:59+00:00")
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.watch = {"symbol": "600001.SH", "reason": "新增客户有望改善收入结构",
                      "metrics": ["price"], "invalid_if": "客户集中度上升"}
        item = self.api.post("/api/watch", json=self.watch).json()
        self.origin = {"kind": "watch", "id": item["id"], "version": item["rev"]}
        self.path = "/api/watch/" + item["id"]
        self.fact = {"date": "2025-01-17", "text": "新签客户增加", "source": "合成公告第 2 页"}
        self.body = {"request_id": str(uuid4()), "previous_id": None, "origin": self.origin,
                     "title": "收入结构", "hypothesis": self.watch["reason"], "invalid_if": self.watch["invalid_if"],
                     "review_on": "2025-01-31", "support": [self.fact], "support_gap": "",
                     "opposition": [], "opposition_gap": "待核实续约率", "authorized": True}

    def draft(self, kind, id, version):
        return self.api.get(f"/api/theses/draft/{kind}/{id}", params={"version": version})

    def save(self, **changes):
        result = self.api.post("/api/theses", json={**self.body, **changes})
        result.raise_for_status()
        return result.json()

    def items(self, **params):
        result = self.api.get("/api/theses", params=params)
        result.raise_for_status()
        return result.json()["items"]

    def test_watch_candidates_are_unsaved_and_require_a_current_source(self):
        event = {"rev": 1, "date": self.fact["date"], "note": self.fact["text"], "source": self.fact["source"]}
        self.api.post(self.path + "/events", json=event).raise_for_status()
        origin = dict(self.origin, version=2)
        before = self.store.path.read_bytes()
        draft = self.draft(**origin).json()
        self.assertEqual(draft["hypothesis"], self.watch["reason"])
        self.assertEqual(draft["invalid_if"], self.watch["invalid_if"])
        self.assertEqual(draft["suggestions"], [self.fact])
        self.assertIn(self.watch["symbol"], draft["origin"]["label"])
        self.assertEqual(self.draft(**self.origin).status_code, 409)
        self.assertEqual(self.api.post("/api/theses", json=self.body).status_code, 409)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(self.save(origin=origin)["origin"], draft["origin"])

    def test_draft_omits_unsafe_or_oversized_fields_without_discarding_valid_ones(self):
        path = self.path + "/events"
        event = {"rev": 1, "date": self.fact["date"], "note": self.fact["text"], "source": "密码：private-fixture"}
        row = self.api.post(path, json=event).json()
        fields = {key: self.watch[key] for key in ("reason", "invalid_if", "metrics")}
        for name, text in [("reason", "Bearer private-fixture"), ("reason", "字" * 1001),
                           ("invalid_if", "[10,12,13]"), ("invalid_if", "字" * 501)]:
            with self.subTest(field=name, length=len(text)):
                update = {**fields, "rev": row["rev"], name: text}
                row = self.api.post(self.path + "/update", json=update).json()
                draft = self.draft("watch", row["id"], row["rev"]).json()
                self.assertEqual(draft["hypothesis"], "" if name == "reason" else fields["reason"])
                self.assertEqual(draft["invalid_if"], "" if name == "invalid_if" else fields["invalid_if"])
                self.assertEqual(draft["suggestions"], [])
                self.assertNotIn("private-fixture", str(draft))

    def test_watch_is_still_current_at_the_commit_boundary(self):
        put = self.store.put

        def edit_before_insert(kind, key, *args, **kwargs):
            if kind == "theses":
                row = self.store.get("watch", self.origin["id"])
                put("watch", row["id"], dict(row, reason="并发修改"), rev=row["rev"])
            return put(kind, key, *args, **kwargs)

        with patch.object(self.store, "put", side_effect=edit_before_insert):
            self.assertEqual(self.api.post("/api/theses", json=self.body).status_code, 409)
        self.assertEqual(self.items(), [])

    def test_report_draft_is_bound_to_selected_excerpt_and_version(self):
        async def answer(message, resume, emit, approve):
            emit("delta", "未归档的分析")
            emit("tool", "replay")
            emit("delta", message)

        self.app.state.chat.run = answer
        sid = self.api.post("/api/sessions", json={"title": "实验"}).json()["id"]
        path = "/api/sessions/" + sid
        versions = []
        for text in ("利润率可能回升。仍需核对成本。", "最新判断已改变。"):
            turn = str(uuid4())
            self.api.post(path + "/turns", json={"request_id": turn, "message": text}).raise_for_status()
            self.api.get(path + "/events").raise_for_status()
            body = {"title": "成本复核", "excerpt": text, "session_id": sid, "turn": turn, "authorized": True,
                    "evidence_date": "2025-01-15", "source": "合成报告第 1 页",
                    "previous_id": versions[-1]["id"] if versions else None}
            versions.append(self.api.post("/api/reports", json=body).json())
        first = versions[0]
        origin = {"kind": "report", "id": first["id"], "version": 1}
        draft = self.draft(**origin).json()
        self.assertIn("利润率可能回升", draft["hypothesis"])
        self.assertNotIn("仍需核对成本", draft["hypothesis"])
        for fragment in ("未归档的分析", "最新判断", sid):
            self.assertNotIn(fragment, str(draft))
        suggestion = draft["suggestions"][0]
        self.assertEqual((suggestion["date"], suggestion["source"]), (first["evidence_date"], first["source"]))
        self.assertEqual(self.items(), [])
        self.assertEqual(self.draft(**dict(origin, version=2)).status_code, 409)
        saved = self.save(origin=origin, hypothesis=draft["hypothesis"], support=[suggestion])
        self.assertEqual(saved["origin"], draft["origin"])

    def test_authorization_and_server_owned_fields(self):
        for change in [{"authorized": False}, {"authorized": 1}, {"authorized": "true"},
                       {"origin": dict(self.origin, label="伪造来源")},
                       {"origin": dict(self.origin, id="0" * 64)},
                       {"origin": dict(self.origin, kind="report")}, {"previous_id": "f" * 64},
                       {"updated": "2024-01-01T00:00:00+00:00"}, {"version": 5}, {"title": " "},
                       {"hypothesis": " "}, {"invalid_if": ""}]:
            with self.subTest(change=change):
                response = self.api.post("/api/theses", json={**self.body, **change})
                self.assertIn(response.status_code, (400, 409, 422))
        self.assertEqual(self.items(), [])
        self.api.headers.clear()
        self.assertEqual(self.draft(**self.origin).status_code, 403)
        self.assertEqual(self.api.get("/api/theses").status_code, 403)
        self.assertEqual(self.api.post("/api/theses", json=self.body).status_code, 403)

    def test_each_side_needs_evidence_or_an_explicit_gap_and_valid_dates(self):
        for change in [{"opposition_gap": " "}, {"support": []}, {"support_gap": "还需核对"},
                       {"context": [self.fact]}, {"context": [dict(self.fact, date="2025-01-21")]},
                       {"support_note": "密码：private-fixture"}, {"opposition_note": "x"*301},
                       {"support": [self.fact, self.fact]}, {"support": [dict(self.fact, source=" ")]},
                       {"support": [dict(self.fact, date="2025-01-21")]},
                       {"opposition": [dict(self.fact, date="2025-02-30")], "opposition_gap": ""},
                       {"review_on": "2025-01-19"}, {"review_on": "2025-02-29"}]:
            with self.subTest(change=change):
                result = self.api.post("/api/theses", json={**self.body, **change})
                self.assertIn(result.status_code, (400, 422))
        self.assertEqual(self.items(), [])
        self.assertEqual(self.save(review_on="2025-01-20")["opposition_gap"], self.body["opposition_gap"])

    def test_private_and_raw_input_is_neither_echoed_nor_saved(self):
        before = self.store.path.read_bytes()
        for change in [{"hypothesis": "令牌：private-fixture"}, {"title": "API_KEY=private-fixture"},
                       {"invalid_if": "Bearer private-fixture"}, {"opposition_gap": "密钥：private-fixture"},
                       {"support": [dict(self.fact, source="https://example.org/?token=private-fixture")]},
                       {"support": [dict(self.fact, text='{"open":12,"close":15}')]},
                       {"opposition": [dict(self.fact, text="日期,收盘价\n2025-01-17,11.50")],
                        "opposition_gap": ""}]:
            with self.subTest(field=list(change)):
                result = self.api.post("/api/theses", json={**self.body, **change})
                self.assertIn(result.status_code, (400, 422))
                self.assertNotIn("private-fixture", result.text)
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_late_evidence_does_not_rewrite_the_previous_shanghai_day(self):
        first = self.save()
        self.assertEqual(self.api.get("/api/theses").json()["today"], "2025-01-20")
        self.clock.return_value = "2025-01-20T16:00:00+00:00"
        late = dict(self.fact, date="2025-01-12", text="补录的反证")
        second = self.save(request_id=str(uuid4()), previous_id=first["id"], opposition=[late], opposition_gap="")
        self.assertEqual(self.items(as_of="2025-01-19"), [])
        self.assertEqual(self.items(as_of="2025-01-20"), [first])
        self.assertEqual(self.items(as_of="2025-01-21"), [second, first])
        self.assertEqual(self.items(), [second, first])
        for day in ("2025-01-22", "2025-02-30", "20250121"):
            self.assertIn(self.api.get("/api/theses", params={"as_of": day}).status_code, (400, 422))

    def test_retries_cannot_fork_versions_or_retarget_recreated_watch(self):
        first = self.save(review_on="2025-01-20")
        self.assertNotIn("authorized", first)
        self.assertNotIn("request_id", first)
        self.assertRegex(first["digest"], "^[0-9a-f]{64}$")
        self.api.post(self.path + "/delete", json={"rev": 1}).raise_for_status()
        self.clock.return_value = "2025-01-21T02:00:00+00:00"
        self.assertEqual(self.save(review_on="2025-01-20"), first)
        revision = {"request_id": str(uuid4()), "previous_id": first["id"], "hypothesis": "新判断"}
        second = self.save(**revision)
        self.assertEqual((second["series_id"], second["version"]), (first["series_id"], 2))
        self.assertEqual(second["origin"], first["origin"])
        self.assertNotEqual(second["digest"], first["digest"])
        self.assertEqual(self.save(**revision), second)
        new = self.api.post("/api/watch", json=dict(self.watch, reason="新建追踪项")).json()
        for change in [{"hypothesis": "覆盖原有请求"},
                       dict(revision, request_id=str(uuid4()), hypothesis="分支")]:
            self.assertEqual(self.api.post("/api/theses", json={**self.body, **change}).status_code, 409)
        forged = dict(self.body, request_id=str(uuid4()), previous_id=second["id"],
                      origin=dict(self.origin, version=new["rev"]))
        self.assertIn(self.api.post("/api/theses", json=forged).status_code, (400, 409, 422))
        self.assertEqual(self.items(), [second, first])

    def test_crossing_midnight_before_insert_requires_review(self):
        midnight = "2025-01-20T16:00:00+00:00"
        self.clock.side_effect = [self.clock.return_value, midnight]
        response = self.api.post("/api/theses", json=dict(self.body, review_on="2025-01-20"))
        self.clock.side_effect = None
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.items(), [])
        first = self.save()
        self.clock.side_effect = [self.clock.return_value, midnight]
        response = self.api.post("/api/theses", json=dict(self.body, previous_id=first["id"]))
        self.clock.side_effect = None
        self.clock.return_value = midnight
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.items(), [first])

    def test_modified_timestamp_cannot_backdate_a_judgment(self):
        saved = self.save()
        row = self.store.get("theses", saved["id"])
        row["updated"] = "2025-01-18T16:00:00+00:00"
        with closing(sqlite3.connect(self.store.path)) as conn, conn:
            conn.execute("UPDATE records SET body=? WHERE kind='theses' AND id=?",
                         (json.dumps(row), saved["id"]))
        self.assertEqual(self.api.get("/api/theses?as_of=2025-01-19").status_code, 400)

    def test_competing_revisions_have_a_single_winner(self):
        first = self.save()
        self.clock.return_value = "2025-01-20T16:00:00+00:00"
        gate = Barrier(2, timeout=5)

        def revise(text):
            body = dict(self.body, request_id=str(uuid4()), previous_id=first["id"], hypothesis=text)
            gate.wait()
            return self.api.post("/api/theses", json=body)

        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(revise, ("修订甲", "修订乙")))
        self.assertCountEqual([r.status_code for r in responses], [200, 409])
        winner, = [r.json() for r in responses if r.is_success]
        self.assertEqual(winner["previous_id"], first["id"])
        self.assertEqual(self.items(), [winner, first])

    def test_modified_content_without_a_matching_digest_cannot_be_read_or_discussed(self):
        first = self.save()
        row = self.store.get("theses", first["id"])
        row["hypothesis"] = "篡改后内容"
        # Bypass normal immutable writes, leaving the recorded version and digest intact.
        with closing(sqlite3.connect(self.store.path)) as conn, conn:
            conn.execute("UPDATE records SET body=? WHERE kind='theses' AND id=?",
                         (json.dumps(row, ensure_ascii=False), first["id"]))
        session = {"title": "回看", "context": {"kind": "thesis", "id": first["id"]}}
        for response in (self.api.get("/api/theses"), self.api.post("/api/sessions", json=session)):
            self.assertEqual(response.status_code, 400)
            self.assertNotIn(row["hypothesis"], response.text)
        self.assertEqual(self.store.all("sessions"), [])

    def test_legacy_retry_keeps_digest_and_new_version_binds_background_and_notes(self):
        old = self.save()
        self.assertFalse({"context", "support_note", "opposition_note"} & old.keys())
        self.assertEqual(self.save(context=[], support_note="", opposition_note=""), old)
        evidence = dict(self.fact, text="产业发展阶段待观察")
        revised = self.save(previous_id=old["id"], request_id=str(uuid4()), context=[evidence],
                            support_note="短期判断可能受到补贴影响", opposition_note="反证仍在核实")
        prompt = context.prompt(self.store, {"kind": "thesis", "id": revised["id"]}, "复核")
        for value in (evidence["text"], revised["support_note"], revised["opposition_note"], "待核观点"):
            self.assertIn(value, prompt)
            self.assertNotIn(value, context.prompt(self.store, {"kind": "thesis", "id": old["id"]}, "复核"))
        self.assertEqual(self.items(), [revised, old])

    def test_legacy_paths_in_thesis_origin_and_session_reference_are_not_sent(self):
        row = self.save()
        ref = {"kind": "thesis", "id": row["id"]}
        with self.assertRaisesRegex(ValueError, "私人路径"):
            context.prompt(self.store, dict(ref, label="~/private/旧论点"), "复核")
        old = dict(row, origin=dict(row["origin"], label=r"C:\Users\private\legacy"))
        with patch("equity_agent_lab.workbench.theses.get_thesis", return_value=old), self.assertRaisesRegex(
                ValueError, "私人路径"):
            context.prompt(self.store, ref, "复核")
        self.assertIn(row["hypothesis"], context.prompt(self.store, ref, "复核"))

    def test_chat_resolves_only_the_chosen_version(self):
        first = self.save()
        session = self.api.post("/api/sessions", json={"title": "回看论点",
                                "context": {"kind": "thesis", "id": first["id"]}}).json()
        self.assertEqual(session["role"], "chat")
        self.save(request_id=str(uuid4()), previous_id=first["id"], hypothesis="后来的判断")
        self.api.post(self.path + "/delete", json={"rev": 1}).raise_for_status()
        prompt = context.prompt(self.store, session["context"], "复核")
        for text in (first["hypothesis"], self.fact["text"], first["opposition_gap"], first["invalid_if"]):
            self.assertIn(text, prompt)
        self.assertNotIn("后来的判断", prompt)
        self.assertNotIn(self.body["request_id"], prompt)
        self.assertEqual(len(self.items()), 2)
