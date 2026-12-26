import json

from lab_case import ServiceCase
from test_facts import report

from equity_agent_lab.workbench import runtime, tasks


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

    def test_historical_dates_never_restrict_the_runner_to_current_quotes(self):
        self.start()
        scopes = []

        async def run(message, resume, emit, approve):
            scopes.append(emit.quote_only)
            emit.activity(model=True)
            emit("delta", "按时间核对")

        self.app.state.chat.run = run
        past = ["查询贵州茅台上一交易日的行情", "前天茅台的股价", "茅台三天前的行情",
                "查贵州茅台2025/01/10的股价", "600519本月初的行情", "贵州茅台1月10日的股价",
                "查贵州茅台20250110的股价", "600519 今天10:30的行情",
                "查前一交易日的股价", "查茅台前五个交易日的行情"]
        live = ["查询贵州茅台当前股价", "帮我查今天的实时行情 600519.SH", "请联网查600519最新价",
                "600519日内实时股价", "请勿分析，只查贵州茅台现价", "只查茅台股价，请勿展开"]
        for i, message in enumerate(past + live):
            with self.subTest(message=message):
                quote = message in live
                self.api.post(self.path+"/turns", json={"request_id": str(i), "message": message}).raise_for_status()
                self.api.get(self.path+"/events").raise_for_status()
                self.assertEqual(scopes[-1], quote)
                self.assertEqual(tasks.plan(message)["kind"], "quote" if quote else "question")

    def test_duplicate_replay_and_safe_summary(self):
        self.start()
        activity=[]
        async def run(message,resume,emit,approve):
            activity.append(1)
            emit.activity(model=True)
            emit.activity(tool=True)
            emit("evidence",{"symbol": "600519.SH","rows": [{"state":"ok"}]})
            emit("delta","sensitive-fixture")
        self.app.state.chat.run=run
        body={"message": "帮我分析贵州茅台","request_id": "same"}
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

    def test_quote_completion_requires_matching_verified_snapshot(self):
        source = report()
        code = source["symbol"]
        quote = source["sections"]["quote"]

        async def run(message, resume, emit, approve):
            self.assertTrue(emit.quote_only)
            client = runtime._Client(None, "active", emit, None)
            if target == "样股":
                result = {"source": "cninfo", "candidates": [{"name": "样股公司", "symbol": code}] * count}
                lookup = {"name": "mcp__equity-lab__stock_lookup", "callId": "l", "arguments": '{"name": "样股"}'}
                reply = {"message": {"toolCallId": "l", "content": [{"type": "text", "text": json.dumps(result)}]}}
                for kind, data in (("tool/call", lookup), ("tool/result", reply)):
                    client.event({"sessionId": "active", "event": {"type": kind, "data": data}})
            args = json.dumps({"scope": scope, "symbol": code})
            call = {"name": "mcp__equity-lab__stock_research", "callId": "q", "arguments": args}
            payload = json.dumps(dict(source, sections={"quote": section}))
            reply = {"message": {"toolCallId": "q", "content": [{"type": "text", "text": payload}]}}
            for kind, data in (("tool/call", call), ("tool/result", reply)):
                client.event({"sessionId": "active", "event": {"type": kind, "data": data}})
            emit("delta", "已获取行情")

        self.app.state.chat.run = run
        sid = self.api.post("/api/sessions", json={"title": "快照", "auto_dispatch": True}).json()["id"]
        path = "/api/sessions/" + sid
        for i, (target, scope, section, expected) in enumerate([
            ("600519.SH", "quote", quote, False),
            ("600001.SZ", "quote", quote, False),
            ("贵州茅台", "quote", quote, False),
            (code, "history", quote, False),
            (code, "quote", {"status": "ok"}, False),
            (code, "quote", dict(quote, price=0), False),
            (code, "quote", dict(quote, status="unavailable"), False),
            (code, "quote", dict(quote, symbol="600519.SH"), False),
            (code, "quote", quote, True),
            ("600001", "quote", dict(quote, status="partial"), True),
            ("样本", "quote", quote, True),
            ("它的", "quote", quote, True),
            ("贵州茅台这只股票的", "quote", quote, False),
            ("样本科技", "quote", quote, False),
            ("科技样本", "quote", quote, False),
            ("样股", "quote", dict(quote, name="样股公司"), False),
            ("样股", "quote", dict(quote, name="样股公司"), True),
        ]):
            count = 1 if expected else 2
            with self.subTest(i=i):
                body = {"request_id": str(i), "message": "只查" + target + "行情"}
                self.api.post(path + "/turns", json=body).raise_for_status()
                self.api.get(path + "/events").raise_for_status()
                item = self.api.get(path + "/task").json()["task"]
                self.assertEqual((item["kind"], item["status"]), ("quote", "done"))
                self.assertEqual(item["step"] == len(item["steps"]), expected)
                if i == 0 or expected:
                    self.assertEqual(item["symbol"], "600519.SH" if i == 0 else code)

    def test_followup_quotes_inherit_only_verified_targets(self):
        snapshot = {"symbol": "600001.SH", "quote_names": ["样本"], "rows": [{"state": "ok"}]}
        for i, message in enumerate(("只看样本最新价，不要分析", "查样本的最新股价", "请问它现在多少钱", "它最新的股票报价是多少？",
                                     "那它的最新价呢", "看看它的最新价", "只查它的报价，不要分析")):
            state = tasks.Task(self.store, f"follow/{i}", "digest", message)
            state.observe(message, snapshot)
            state.update(status="done")
            self.assertEqual((state.data["kind"], state.data["symbol"], state.data["step"]),
                             ("quote", "600001.SH", 3), message)
        state = tasks.Task(self.store, "follow/switch", "digest", "只查样本科技的价格行情")
        state.observe("只查样本科技的价格行情", snapshot)
        self.assertFalse(state.evidence)

    def test_per_turn_quote_limit_and_progress(self):
        self.start()
        calls = []
        async def run(message,resume,emit,approve):
            calls.append(emit.quote_only)
            emit.activity(model=True)
            emit("delta","没有资料")
        self.app.state.chat.run=run
        for i,message in enumerate(["只看贵州茅台最新价，不要分析","分析贵州茅台"]):
            self.api.post(self.path+"/turns",json={"request_id": str(i),"message": message}).raise_for_status()
            self.api.get(self.path+"/events")
            item=self.api.get(self.path+"/task").json()["task"]
            self.assertLess(item["step"],len(item["steps"]))
        self.assertEqual(calls,[True,False])
        item=tasks.Task(self.store,self.key+"/test","digest","分析贵州茅台")
        item.update(symbol="600519.SH")
        before=item.data["step"]
        item.update(model=True)
        self.assertGreaterEqual(item.data["step"],before)
