import json
from unittest.mock import patch

from lab_case import ServiceCase
from equity_agent_lab.workbench import experiments
from equity_agent_lab.workbench.strategies import strategies


class ExperimentPreview(ServiceCase):
    def test_plan_and_confirm_separate(self):
        calls=[]
        async def run(message, resume, emit, approve):
            calls.append(emit.preview_only)
            emit("delta","样例研究")
        self.app.state.chat.run=run
        key=self.api.post("/api/sessions",json=dict(title="实验")).json()["id"]
        path="/api/sessions/"+key
        request=dict(message="用合成样本回测连续下跌3天买入，持有5天卖出",request_id="a")
        before=strategies(self.store)
        for _ in range(2):
            self.api.post(path+"/turns",json=request).raise_for_status()
            self.api.get(path+"/events")
        result=self.api.get(path+"/task").json()["task"]["strategy"]
        self.assertEqual(result["source"],"sample")
        self.assertIsNotNone(result["summary"])
        offline = self.api.post("/api/tasks/strategy-preview",json=dict(message=request["message"])).json()
        self.assertEqual(offline["summary"],result["summary"])
        self.assertNotIn("equity_curve",json.dumps(result))
        self.assertEqual(calls,[True])
        self.assertEqual(before,strategies(self.store))
        self.assertFalse(self.store.all("lab"))

    def test_requested_benchmark_cannot_be_overwritten(self):
        real = experiments.prepare({"id":"task"},"组合回测 合成样本 连跌3日买入 持有5日卖出 基准中证500")
        self.assertFalse(real.get("preflight_id"))
        self.assertFalse(real.get("summary"))
        duplicate = experiments.prepare({"id":"t"},"组合回测 合成样本 连跌3日买入 持有5日卖出 基准沪深300 基准沪深300")
        self.assertFalse(duplicate.get("preflight_id"))

    def test_forbidden_role_does_not_issue_queries(self):
        self.app.state.chat.run = self.fail
        key = self.api.post("/api/sessions",json=dict(title="角色",agent_id="valuation")).json()["id"]
        r = self.api.post("/api/sessions/"+key+"/turns",
                          json=dict(request_id="x",message="用合成样本回测连续下跌3天买入，持有5天卖出"))
        self.assertEqual(r.status_code,400)
        self.assertFalse(self.store.all("turns"))

    def test_portfolio_preflight_alone(self):
        spec = strategies(self.store)[0]
        spec.pop("id")
        proposal = dict(mode="portfolio",source="sample",definition=spec,summary=None,gaps=[],assumptions=[])
        with patch("equity_agent_lab.workbench.strategy_draft.preview",return_value=proposal):
            result = experiments.prepare({"id":"task"},"组合")
        self.assertEqual(len(result["preflight_id"]),64)
        self.assertIn("成交时点","".join(result["assumptions"]))
        self.assertFalse(self.store.all("lab"))
        self.assertFalse((self.root/"results").exists())
