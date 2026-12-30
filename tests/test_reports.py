import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab.workbench.reports import (
    Archive,
    _archive,
    create_document,
    get_active_report,
    get_report,
)
from equity_agent_lab.workbench.store import Conflict


class ReportTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.chat = self.app.state.chat
        self.session = self.api.post("/api/sessions", json={
            "title": "研究", "context": {"kind": "strategy", "id": self.ids[0]}}).json()
        self.path = "/api/sessions/" + self.session["id"]
        self.payload = {"session_id": self.session["id"], "turn": "first", "title": "策略判断",
                        "excerpt": "结论\n继续观察", "evidence_date": "2025-01-17",
                        "source": "合成样本第 2 段", "authorized": True}

    def answer(self, text, turn="first", state="done"):
        async def run(message, resume, emit, approve):
            emit("delta", "阶段性分析")
            emit("tool", "private_tool")
            emit("delta", text[:3])
            emit("delta", text[3:])
            if state == "error":
                raise ValueError("private_error")
            if state == "wait":
                await asyncio.sleep(30)

        self.chat.run = run
        self.api.post(self.path + "/turns", json={"message": "private_prompt", "request_id": turn}).raise_for_status()
        if state != "wait":
            self.api.get(self.path + "/events").raise_for_status()

    def post(self, **changes):
        return self.api.post("/api/reports", json={**self.payload, **changes})

    def test_legacy_document_path_can_be_viewed_but_not_sent_to_the_model(self):
        from equity_agent_lab.workbench import context
        for field in ("source", "excerpt", "title"):
            values = {"source": "公告", "title": "文档", "excerpt": "观点", field: "~/private/材料"}
            with patch("equity_agent_lab.workbench.reports.check_research_text"):
                doc = create_document(self.store, request_id=field, summary="简评",
                                      evidence_date="2025-01-17", **values)
            self.assertEqual(get_active_report(self.store, doc["id"])[field], values[field])
            with self.assertRaisesRegex(ValueError, "私人路径"):
                context.prompt(self.store, {"kind": "report", "id": doc["id"]}, "总结")

    def test_only_selected_text_and_context_survive_an_idempotent_archive(self):
        self.answer("前言结论\n继续观察后记")
        archived = self.post().json()
        self.assertEqual(set(archived), {"id", "series_id", "version", "previous_id", "session_id", "turn",
                                        "title", "excerpt", "evidence_date", "source", "updated", "context", "digest"})
        self.assertEqual(archived["version"], 1)
        self.assertIsNone(archived["previous_id"])
        self.assertEqual(archived["excerpt"], self.payload["excerpt"])
        self.assertEqual(archived["context"], self.session["context"])
        self.assertRegex(archived["digest"], "^[0-9a-f]{64}$")
        self.assertEqual(self.post().json(), archived)
        self.chat.streams.clear()
        self.assertEqual(self.post().json(), archived)
        self.assertEqual(self.api.get("/api/reports").json(), [dict(archived, deleted=False)])
        self.assertEqual(get_report(self.store, archived["id"]), archived)
        for fragment in ("private_tool", "private_prompt", "前言", "后记"):
            self.assertNotIn(fragment.encode(), self.store.path.read_bytes())

    def test_deleted_excerpt_cannot_create_a_revision_or_implicitly_restore(self):
        self.answer(self.payload["excerpt"])
        archived = self.post().json()
        path = "/api/reports/" + archived["id"] + "/status"
        self.api.post(path, json={"deleted": True}).raise_for_status()
        self.assertEqual(self.post().status_code, 409)
        self.assertEqual(self.post(previous_id=archived["id"]).status_code, 409)
        self.assertEqual(self.api.get("/api/reports").json(), [dict(archived, deleted=True)])
        self.api.post(path, json={"deleted": False}).raise_for_status()
        self.assertEqual(self.post().json(), archived)

    def test_authorization_and_exact_source_turn_are_required(self):
        self.answer("结论\n继续观察")
        self.answer("另一条结论", turn="second")
        for changes in ({"authorized": False}, {"authorized": 1}, {"authorized": "true"},
                        {"evidence_date": "2999-01-01"}, {"evidence_date": "2025-02-30"},
                        {"excerpt": "private_prompt"}, {"excerpt": "private_tool"},
                        {"excerpt": "结论观察"}, {"excerpt": "另一条结论"},
                        {"excerpt": "阶段性分析"}, {"excerpt": "分析结论"},
                        {"excerpt": "字" * 4001}, {"source": " "}, {"title": " "},
                        {"turn": "unknown"}, {"session_id": "0" * 32}):
            with self.subTest(fields=list(changes)):
                self.assertIn(self.post(**changes).status_code, (400, 422))
        self.assertEqual(self.store.all("reports"), [])

    def test_partial_cancelled_and_failed_replies_cannot_be_archived(self):
        self.answer(self.payload["excerpt"], state="error")
        self.assertEqual(self.post().status_code, 400)
        self.answer(self.payload["excerpt"], turn="pending", state="wait")
        self.assertEqual(self.post(turn="pending").status_code, 400)
        self.api.post(self.path + "/cancel", json={"turn": "pending"}).raise_for_status()
        self.api.get(self.path + "/events").raise_for_status()
        self.assertEqual(self.post(turn="pending").status_code, 400)
        self.assertEqual(self.api.get("/api/reports").json(), [])

    def test_sensitive_or_raw_text_in_visible_reply_and_metadata_is_rejected(self):
        fragments = ['{"open":11,"close":12}', "2025-01-02,11,12,10,12,10000", "[12,13,14]",
                     "日期,收盘价\n2025-01-02,10.20\n2025-01-03,10.30",
                     "| 日期 | 收盘价 |\n|---|---|\n| 2025-01-02 | 10.20 |\n| 2025-01-03 | 10.30 |",
                     "2025-01-02,10.20\n2025-01-03,10.30",
                     "| 2025-01-02 | 10.20 |\n| 2025-01-03 | 10.30 |",
                     "sk-untrusted123", "API_KEY=untrusted", "Bearer untrusted", "令牌：untrusted",
                     "tool_result: private", "```csv\n1,2\n```"]
        self.answer("\n".join(fragments + [self.payload["excerpt"]]))
        for text in fragments:
            with self.subTest(fragment=text):
                self.assertEqual(self.post(excerpt=text).status_code, 400)
        self.assertEqual(self.post(source="https://example.org/?token=untrusted").status_code, 400)
        self.assertEqual(self.post(title="密钥：untrusted").status_code, 400)
        self.assertEqual(self.post(title="日期,收盘价").status_code, 400)
        self.assertEqual(self.post(source="| 日期 | 收盘价 |").status_code, 400)
        self.assertEqual(self.store.all("reports"), [])
        self.assertEqual(self.post().status_code, 200)
        self.assertNotIn(b"untrusted", self.store.path.read_bytes())

    def test_same_series_diff_in_requested_direction_and_stale_base_conflict(self):
        self.answer(self.payload["excerpt"])
        first = self.post().json()
        text = "结论\n等待新证据"
        self.answer(text, turn="second")
        request = {"turn": "second", "excerpt": text, "previous_id": first["id"]}
        self.assertEqual(self.post(**request, title="其他").status_code, 400)
        second = self.post(**request).json()
        self.assertEqual(second["series_id"], first["series_id"])
        self.assertEqual(second["version"], 2)
        self.assertEqual(self.post(**request).json(), second)
        self.assertEqual(self.post(**request, source="不同证据").status_code, 409)
        self.assertEqual(self.post().json(), first)
        other = self.post(title="独立报告").json()
        self.assertEqual(self.api.get("/api/reports/" + first["id"] + "/compare/" + other["id"]).status_code, 400)
        for a, b in ((first, second), (second, first)):
            report = self.api.get("/api/reports/" + a["id"] + "/compare/" + b["id"]).json()
            self.assertEqual(report, {"before_id": a["id"], "after_id": b["id"], "lines": [
                {"kind": "same", "text": "结论"},
                {"kind": "removed", "text": a["excerpt"].splitlines()[1]},
                {"kind": "added", "text": b["excerpt"].splitlines()[1]}]})

    def test_concurrent_edits_cannot_fork_a_version(self):
        self.answer(self.payload["excerpt"])
        first = self.post().json()
        self.answer("新结论甲和新结论乙", turn="second")
        gate, put = Barrier(2, timeout=5), self.store.put

        def competing_insert(*args, **kwargs):
            gate.wait()
            return put(*args, **kwargs)

        def edit(text):
            body = Archive(**dict(self.payload, previous_id=first["id"], turn="second", excerpt=text))
            try:
                return _archive(self.store, self.chat, body)
            except Conflict:
                return None

        with patch.object(self.store, "put", side_effect=competing_insert), ThreadPoolExecutor(2) as pool:
            winner, = [saved for saved in pool.map(edit, ["新结论甲", "新结论乙"]) if saved]
        self.assertEqual(winner["previous_id"], first["id"])
        self.assertEqual(self.api.get("/api/reports").json(),
                         [dict(winner, deleted=False), dict(first, deleted=False)])


class DocumentTests(ServiceCase):
    def save(self, **fields):
        body = {"request_id": "stock_1", "title": "合成研究", "excerpt": "结论。" * 10000,
                "summary": "盈利需验证", "source": "合成试验", "evidence_date": "2025-01-17",
                "symbol": "600519"}
        return create_document(self.store, **dict(body, **fields))

    def test_full_document_is_bound_to_request_and_immutable(self):
        with ThreadPoolExecutor(2) as pool:
            first, retry = pool.map(lambda _: self.save(), range(2))
        self.assertEqual(first, retry)
        self.assertEqual(first["symbol"], "600519.SH")
        self.assertEqual(len(first["excerpt"]), 30000)
        self.assertIsNone(first["session_id"])
        for changes in ({"source": "其他来源"}, {"summary": "不同观点"}, {"symbol": "600001"}):
            with self.assertRaises(Conflict):
                self.save(**changes)
        self.assertEqual(self.api.get("/api/reports").json(), [dict(first, deleted=False)])

    def test_document_input_validation(self):
        for changes in ({"excerpt": "文" * 30001}, {"summary": "API_KEY=unsafe"},
                        {"source": "https://example.org/a?token=unsafe"},
                        {"excerpt": "日期,收盘价\n2025-01-01,11"}, {"excerpt": " "},
                        {"symbol": "600519.SZ"}, {"evidence_date": "2999-01-01"}):
            with self.assertRaises(ValueError):
                self.save(**changes)
        self.assertEqual(self.store.all("reports"), [])

    def test_trash_is_separate_from_evidence_and_restores_the_same_document(self):
        doc = self.save()
        key = doc["id"]
        path = "/api/reports/" + key + "/status"
        original = self.store.get("reports", key)
        self.assertEqual(self.api.post(path, json={"deleted": 1}).status_code, 422)
        for value in (True, True, False, False):
            result = self.api.post(path, json={"deleted": value})
            self.assertEqual(result.json(), dict(doc, deleted=value))
            self.assertEqual(self.api.get("/api/reports").json(), [result.json()])
            self.assertEqual(self.store.get("reports", key), original)
            self.assertEqual(get_report(self.store, key), doc)
            self.assertEqual(self.store.get("report_status", key)["rev"], 1 if value else 2)
            home = self.api.get("/api/dashboard").json()
            self.assertEqual(key in {c["id"] for c in home["changes"]}, not value)
            if value:
                with self.assertRaises(Conflict):
                    get_active_report(self.store, key)
                with self.assertRaises(Conflict):
                    self.save()
            else:
                self.assertEqual(get_active_report(self.store, key), doc)
