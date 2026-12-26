from lab_case import ServiceCase

from equity_agent_lab.workbench import drafts

FACT = {"kind": "originals","state": "ok","text": "已定位权益分派公告第 1 页",
        "source": "合成公告 P1","date": "2025-02-01","url": None}
ANSWER = ("研究论点：合成公司经营趋势待核实\n支持依据：披露了派息方案\n反方证据：现金流承压\n"
          "失效条件：现金流未能覆盖股利\n产业链：原材料 | 加工 | 成本转嫁 | 传导比例未知")


class Drafts(ServiceCase):
    def test_ephemeral_draft_from_actual_final_answer_no_writes(self):
        async def fixture(message,resume,emit,approve):
            emit("delta","不应带入草稿的前言")
            emit("evidence",{"symbol": "600001.SH","rows": [{"state": "ok"}],"facts": [FACT]})
            emit("delta",ANSWER)
        self.app.state.chat.run=fixture
        key=self.api.post("/api/sessions",json={"title":"草稿"}).json()["id"]
        path="/api/sessions/"+key
        body={"message": "帮我分析合成公司 600001","request_id": "initial"}
        self.api.post(path+"/turns",json=body).raise_for_status()
        self.api.get(path+"/events")
        task=self.api.get(path+"/task").json()["task"]
        item=task["draft"]
        self.assertEqual(item["excerpt"],ANSWER)
        self.assertEqual(item["hypothesis"],"合成公司经营趋势待核实")
        self.assertEqual(item["event"]["source"],FACT["source"])
        self.assertEqual(item["chain"]["downstream"],"加工")
        self.assertTrue(item["gaps"])
        self.assertEqual(len(item["digest"]),64)
        self.assertNotIn("派息",str(self.store.all("turns")))
        for kind in ["reports","theses","events","chains"]:
            self.assertFalse(self.store.all(kind))
        self.app.state.chat.drafts.clear()
        self.assertNotIn("draft",self.api.get(path+"/task").json()["task"])

    def test_require_same_company_and_verified_receipts(self):
        data={"kind": "company","symbol": "600001.SH","id": "a"}
        first={"symbol": data["symbol"],"facts": [FACT]}
        other=dict(first,symbol="600002.SH")
        for evidence in [[],[first,other],[other],[dict(first,facts=[])]]:
            self.assertIsNone(drafts.compose(data,ANSWER,evidence))
        self.assertIsNone(drafts.compose(data,"token: do-not-send",[first]))
        self.assertIsNone(drafts.compose(dict(data,kind="quote"),ANSWER,[first]))
        self.assertIsNone(drafts.compose(data,"",[first]))
        unidentified=drafts.compose(data,"证据不完整",[first])
        self.assertFalse(unidentified["hypothesis"])
        self.assertIn("缺失","".join(unidentified["gaps"]))

    def test_explicit_symbols_and_conflicting_answer(self):
        for text in ("分析600001股票和600002股价","分析600001和600002", "分析600001.SZ", "分析sz600001", "600001.HK"):
            self.assertIsNone(drafts.resolve_codes(text))
        self.assertEqual(drafts.resolve_codes("600001.SH 603200元 20251231 https://a.org/600002"),{"600001.SH"})
        first={"symbol": "600001.SH","facts": [FACT]}
        data={"kind": "company","symbol": "600001.SH","id": "a"}
        self.assertIsNone(drafts.compose(data,"分析600002.SH",[first]))
        self.assertIsNone(drafts.compose(data,ANSWER,[dict(first,facts=[dict(FACT,state="conflict")])]))
        self.assertIsNone(drafts.compose(dict(data,ambiguous=True),ANSWER,[first]))
