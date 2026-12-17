from lab_case import ServiceCase
from test_drafts import FACT, ANSWER


class ArchiveFlow(ServiceCase):
    def setUp(self):
        super().setUp()
        async def fixture(message,resume,emit,approve):
            emit("evidence",dict(symbol="600001.SH",rows=[dict(state="ok")],facts=[FACT]))
            emit("delta",ANSWER)
        self.app.state.chat.run=fixture
        self.key = self.api.post("/api/sessions",json=dict(title="审阅")).json()["id"]
        self.path="/api/sessions/"+self.key
        self.task=self.send("a","分析合成公司600001")
        self.body=dict(task_id=self.task["id"],digest=self.task["draft"]["digest"],epoch=1,
                       selected=["report","thesis"],edits={"hypothesis":"增长需复核"})

    def send(self,key,message):
        self.api.post(self.path+"/turns",json=dict(request_id=key,message=message)).raise_for_status()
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
        task=self.send("s","用合成样本回测连续下跌3天买入，持有5天卖出")
        body=self.authorize(dict(self.body,task_id=task["id"],digest=task["strategy"]["digest"],
                                 selected=["strategy"],edits={"strategy_name":"preview-demo"}))
        saved=self.confirm(body)["saved"]
        self.assertEqual(self.store.get("strategies",saved["strategy"])["definition"]["name"],"preview-demo")
        self.assertFalse(self.store.all("lab"))
        self.assertFalse(self.store.all("reports"))
