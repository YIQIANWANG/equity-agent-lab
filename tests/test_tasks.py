from lab_case import ServiceCase
from equity_agent_lab.workbench import tasks


class PlannedTasks(ServiceCase):
    def start(self):
        self.key = self.api.post("/api/sessions",json={"title":"测试"}).json()["id"]
        self.path = "/api/sessions/"+self.key

    def test_plans_do_not_access_tools(self):
        for message,kind in [("只查600519行情","quote"),("只看贵州茅台最新价，不要分析","quote"),("帮我分析贵州茅台","company"),
                             ("连跌3天买入持有5天卖出","strategy"),("10日均线回测","strategy"),("持续跟踪未来复核","tracking"),
                             ("你好","question")]:
            proposal = self.api.post("/api/tasks/preview",json={"message":message}).json()
            self.assertEqual(proposal["kind"],kind)
            self.assertEqual(proposal["model_limit"],12)
            if kind=="quote":
                self.assertNotIn("财务",proposal["scope"])
        self.assertFalse(self.store.all("turns"))

    def test_duplicate_replay_and_safe_summary(self):
        self.start()
        activity=[]
        async def run(message,resume,emit,approve):
            activity.append(1)
            emit.activity(model=True)
            emit.activity(tool=True)
            emit("evidence",dict(symbol="600519.SH",rows=[{"state":"ok"}]))
            emit("delta","sensitive-fixture")
        self.app.state.chat.run=run
        body=dict(message="帮我分析贵州茅台",request_id="same")
        for _ in range(2):
            self.assertEqual(self.api.post(self.path+"/turns",json=body).status_code,200)
            self.api.get(self.path+"/events")
        record=self.api.get(self.path+"/task").json()["task"]
        self.assertEqual((record["kind"],record["status"],record["model_calls"],record["tool_calls"]),
                         ("company","done",1,1))
        self.assertEqual(activity,[1])
        self.assertEqual(record["symbol"],"600519.SH")
        self.assertEqual(self.api.post(self.path+"/turns",json=dict(body,message="另一条")).status_code,409)
        self.assertNotIn("sensitive-fixture",str(self.store.all("turns")))
        self.assertNotIn("贵州茅台",str(self.store.all("turns")))
        self.assertFalse(self.store.all("reports"))

    def test_interruption_and_budget(self):
        self.start()
        task = tasks.Task(self.store,self.key+"/interrupted","test","跟踪000001")
        for _ in range(12):
            task.update(model=True)
        with self.assertRaises(ValueError):
            task.update(model=True)
        item = self.api.get(self.path+"/task").json()["task"]
        self.assertEqual(item["status"],"interrupted")
        self.assertEqual(item["symbol"],"000001.SZ")
        self.assertFalse(self.store.all("jobs"))

    def test_per_turn_quote_limit_and_progress(self):
        self.start()
        calls = []
        async def run(message,resume,emit,approve):
            calls.append(emit.quote_only)
            emit.activity(model=True)
            emit("delta","没有资料")
        self.app.state.chat.run=run
        for i,message in enumerate(["只看贵州茅台最新价，不要分析","分析贵州茅台"]):
            self.api.post(self.path+"/turns",json=dict(request_id=str(i),message=message)).raise_for_status()
            self.api.get(self.path+"/events")
            item=self.api.get(self.path+"/task").json()["task"]
            self.assertLess(item["step"],len(item["steps"]))
        self.assertEqual(calls,[True,False])
        item=tasks.Task(self.store,self.key+"/test","digest","分析贵州茅台")
        item.update(symbol="600519.SH")
        before=item.data["step"]
        item.update(model=True)
        self.assertGreaterEqual(item.data["step"],before)
