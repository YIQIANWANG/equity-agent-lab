from lab_case import ServiceCase


class ReportChat(ServiceCase):
    def test_discussion_uses_the_referenced_archive_after_a_new_version(self):
        captured = []

        async def answer(prompt, resume, emit, approve):
            captured.append(prompt)
            emit("delta", "结论" + str(len(captured)))

        self.app.state.chat.run = answer
        session = self.api.post("/api/sessions", json={"title":"研究"}).json()["id"]

        def send(sid, turn):
            url = "/api/sessions/" + sid
            self.api.post(url + "/turns", json={"request_id": turn, "message": "复核"}).raise_for_status()
            self.api.get(url + "/events").raise_for_status()

        send(session, "first")
        base = {"session_id": session, "title": "实验复盘", "source": "合成实验材料第六页",
                "evidence_date": "2025-01-17", "authorized": True}
        v1 = self.api.post("/api/reports", json=dict(base, turn="first", excerpt="结论1")).json()
        send(session, "second")
        v2 = self.api.post("/api/reports", json=dict(base, turn="second", excerpt="结论2",
                                                   previous_id=v1["id"])).json()
        self.assertEqual(v2["version"], 2)
        ctx = {"title":"版本研究", "context":{"kind":"report", "id":v1["id"]}}
        sid = self.api.post("/api/sessions", json=ctx).json()["id"]
        send(sid, "third")
        self.assertIn("结论1", captured[-1])
        self.assertNotIn("结论2", captured[-1])
        self.assertIn(v1["digest"], captured[-1])
        self.assertNotIn(session, captured[-1])

    def test_history_to_report_preserves_traceability_and_rejects_unsourced_text(self):
        from validation_fixture import portfolio, validation_fixture
        with validation_fixture():
            run = self.api.post("/api/validation", json=dict(portfolio(), strategies=self.ids, save=True)).json()
        key = run["id"]
        result = run["summary"]
        ctx = {"title": "复核", "context": {"kind": "record", "id": key}}
        sid = self.api.post("/api/sessions", json=ctx).json()["id"]
        returns = result["out_of_sample"]["results"][0]["portfolio"]["return_pct"]
        excerpt = f"样本外组合收益为 {returns}%"

        async def answer(prompt, resume, emit, approve):
            self.assertIn(key, prompt)
            emit("delta", excerpt[:4])
            emit("delta", excerpt[4:])

        self.app.state.chat.run = answer
        url = "/api/sessions/" + sid
        self.api.post(url + "/turns", json={"request_id": "replay", "message": "总结样本外"}).raise_for_status()
        self.api.get(url + "/events").raise_for_status()
        archive = {"session_id": sid, "turn": "replay", "title": "组合复核", "excerpt": excerpt,
                   "source": "组合实验 " + key, "evidence_date": "2025-01-24", "authorized": True}
        self.assertEqual(self.api.get("/api/reports").json(), [])
        self.assertGreaterEqual(self.api.post("/api/reports", json=dict(archive, excerpt="虚构结论")).status_code, 400)
        record = self.api.post("/api/reports", json=archive).json()
        self.assertEqual(record["context"]["id"], key)
        self.assertEqual(record["excerpt"], "样本外组合收益为 0.4548%")
        self.assertNotIn("histories", str(record))


    def test_must_not_stitch_phrases_across_tool_invocation(self):
        session = self.api.post("/api/sessions", json={"title":"核对"}).json()["id"]
        url = "/api/sessions/" + session

        async def answer(prompt, resume, emit, approve):
            emit("delta", "当前数据不足")
            emit("tool", "replay")
            emit("delta", "支持原有")
            emit("delta", "假设。")
        self.app.state.chat.run = answer
        self.api.post(url + "/turns", json={"request_id": "control", "message": "研究"}).raise_for_status()
        self.api.get(url + "/events").raise_for_status()
        req = {"session_id": session, "turn": "control", "title": "合成检验", "evidence_date": "2025-01-17",
               "source": "合成实验第 1 页", "authorized": True}
        for excerpt in ("不足支持原有假设。", "当前数据不足"):
            self.assertEqual(self.api.post("/api/reports", json=dict(req, excerpt=excerpt)).status_code, 400)
        self.api.post("/api/reports", json=dict(req, excerpt="支持原有假设。")).raise_for_status()
