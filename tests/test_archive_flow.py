from lab_case import ServiceCase
from test_drafts import ANSWER, FACT


class ArchiveFlow(ServiceCase):
    def setUp(self):
        super().setUp()
        self.facts = [FACT]
        async def fixture(message,resume,emit,approve):
            emit("evidence",{"symbol": "600001.SH","rows": [{"state": "ok"}],"facts": self.facts})
            emit("delta",ANSWER)
        self.app.state.chat.run=fixture
        self.key = self.api.post("/api/sessions",json={"title": "审阅"}).json()["id"]
        self.path="/api/sessions/"+self.key
        self.task=self.send("a","分析合成公司600001")
        self.body={"task_id": self.task["id"],"digest": self.task["draft"]["digest"],"epoch": 1,
                   "selected": ["report","thesis"],"edits": {"hypothesis":"增长需复核"}}

    def send(self,key,message):
        self.api.post(self.path+"/turns",json={"request_id": key,"message": message}).raise_for_status()
        self.api.get(self.path+"/events")
        return self.api.get(self.path+"/task").json()["task"]

    def post(self,body,code=200,action="preview"):
        reply=self.api.post(self.path+"/archive/"+action,json=body)
        self.assertEqual(reply.status_code,code,reply.text)
        return reply.json()

    def confirm(self,body,code=200):
        return self.post(body,code,"confirm")

    def authorize(self,body):
        return dict(body,approval=self.post(body)["approval"],authorized=True)

    def test_evidence_indices_bound_to_draft_direction_and_checked_before_writes(self):
        self.facts += [dict(FACT, text="单源线索", state="partial"), dict(FACT, text="报表冲突", state="conflict"),
                       dict(FACT, text="未来证据", date="2999-01-01"), dict(FACT, text="已核实 600002.SH"),
                       dict(FACT, source="600002.SH · 合成财报"), dict(FACT, symbol="600002.SH"),
                       dict(FACT, text="密码：private-sample"), dict(FACT, text="其他公司", date="2025-02-30")]
        task = self.send("more", "继续分析合成公司600001")
        body = dict(self.body, task_id=task["id"], digest=task["draft"]["digest"])
        entry = {"index": 0, "side": "context"}
        for index in range(1, len(self.facts) + 1):
            with self.subTest(index=index):
                self.post(dict(body, evidence=[dict(entry, index=index)]), 400)
        for malformed in (None, [dict(entry, index=True)], [dict(entry, index="0")], [dict(entry, index=-1)],
                          [dict(entry, index=0.0)], [dict(entry, side="neutral")], [dict(entry, text="伪造内容")],
                          [dict(entry, source="其他来源")], [entry] * 13):
            self.post(dict(body, evidence=malformed), 422)
        self.post(dict(body, evidence=[entry, dict(entry, side="support")]), 400)
        self.post(dict(body, selected=["report"], edits={}, evidence=[entry]), 400)
        self.post(dict(body, digest=self.body["digest"], evidence=[entry]), 409)
        fallback = self.post(dict(body, evidence=[]))
        self.assertIn(FACT["source"], str(fallback["summary"]))
        self.assertNotIn("600002.SH", str(fallback["summary"]))
        accepted = self.authorize(dict(body, evidence=[entry]))
        for update in ([], [dict(entry, side="support")]):
            self.confirm(dict(accepted, evidence=update), 409)
        self.confirm(dict(accepted, authorized=False), 400)
        self.assertFalse(self.store.all("reports"))
        self.assertFalse(self.store.all("theses"))
        saved = self.confirm(accepted)
        self.assertEqual(self.confirm(accepted), saved)
        thesis = self.store.get("theses", saved["saved"]["thesis"])
        self.assertEqual(thesis["context"][0]["text"], FACT["text"])
        self.assertEqual(thesis["support_note"], "披露了派息方案")
        self.assertEqual(thesis["opposition_note"], "现金流承压")

    def test_explicit_empty_evidence_keeps_exact_matches_unverified(self):
        body = dict(self.body, evidence=[], edits={"support": FACT["text"]})
        preview = self.post(body)["summary"]
        self.assertIn("支持待核观点 · " + FACT["text"], preview)
        self.assertFalse(any(s.startswith("支持证据") for s in preview))
        saved = self.confirm(self.authorize(body))
        thesis = self.store.get("theses", saved["saved"]["thesis"])
        self.assertEqual(thesis["support"], [])
        self.assertEqual(thesis["support_note"], FACT["text"])
        self.assertTrue(thesis["support_gap"])

    def test_all_confirmation_atomic_and_recoverable(self):
        self.send("b","另一条问题")
        rows=self.api.get(self.path+"/materials").json()
        self.assertEqual(rows[0]["id"],self.task["id"])
        body=self.authorize(dict(self.body,selected=["report","thesis","event","chain","pool"],
                                 edits={"chain_side":"upstream"}))
        self.assertFalse(self.store.all("reports"))
        self.confirm(dict(body,authorized=False),400)
        self.confirm(dict(body,approval="0"*64),409)
        self.confirm(dict(body,edits=dict(body["edits"],hypothesis="更改观点")),409)
        self.assertFalse(self.store.all("reports"))
        result=self.confirm(body)
        self.assertEqual(set(result["saved"]),set(body["selected"]))
        self.assertEqual(self.confirm(body),result)
        self.assertEqual(len(self.store.all("reports")),1)
        self.assertEqual(self.api.get(self.path+"/materials").json()[0]["archive"],dict(result,review_id=None))
        self.app.state.chat.drafts.clear()
        self.assertEqual(self.confirm(body),result)

    def test_preview_describes_values_and_gaps(self):
        preview = self.post(self.body)
        self.assertIn("增长需复核",str(preview["summary"]))
        self.assertIn("支持缺口",str(preview["summary"]))
        other = self.post(dict(self.body,edits={"hypothesis":"不同论点","support":FACT["text"]}))
        self.assertNotEqual(other["summary"],preview["summary"])
        self.assertIn("支持证据",str(other["summary"]))
        self.assertFalse(self.store.all("theses"))

    def test_unselected_and_stale(self):
        body=self.authorize(dict(self.body,selected=["report"],edits={}))
        self.post(dict(self.body,selected=["thesis"]),400)
        self.post(dict(self.body,edits={"password":"hidden"}),400)
        self.confirm(dict(body,digest="a"*64),409)
        self.confirm(dict(body,epoch=2),409)
        result=self.confirm(body)
        self.assertEqual(set(result["saved"]),{"report"})
        self.assertFalse(self.store.all("theses"))

    def test_strategy_and_conflict(self):
        task=self.send("s","预览策略 600519.SH 2025-01-06 至 2025-01-17 连续下跌3天买入，持有5天卖出")
        body=self.authorize(dict(self.body,task_id=task["id"],digest=task["strategy"]["digest"],
                                 selected=["strategy"],edits={"strategy_name":"preview-demo"}))
        saved=self.confirm(body)["saved"]
        self.assertEqual(self.store.get("strategies",saved["strategy"])["definition"]["name"],"preview-demo")
        self.assertFalse(self.store.all("lab"))
        self.assertFalse(self.store.all("reports"))
