import json
from unittest.mock import patch

from lab_case import ServiceCase
from equity_agent_lab.workbench import experiments, runtime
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
        request=dict(message="预览策略 600519.SH 2025-01-06 至 2025-01-17 连续下跌3天买入，持有5天卖出",request_id="a")
        before=strategies(self.store)
        for _ in range(2):
            self.api.post(path+"/turns",json=request).raise_for_status()
            self.api.get(path+"/events")
        result=self.api.get(path+"/task").json()["task"]["strategy"]
        self.assertEqual(result["source"],"online")
        self.assertEqual(result["gaps"], [])
        self.assertFalse(result["executed"])
        self.assertIsNone(result["summary"])
        offline = self.api.post("/api/tasks/strategy-preview",json=dict(message=request["message"])).json()
        self.assertEqual(offline["definition"],result["definition"])
        self.assertNotIn("equity_curve",json.dumps(result))
        self.assertEqual(calls,[True])
        self.assertEqual(before,strategies(self.store))
        self.assertFalse(self.store.all("lab"))

    def test_saved_version_needs_confirmed_backtest_instead_of_an_empty_draft(self):
        async def run(message, resume, emit, approve):
            self.assertFalse(getattr(emit, "preview_only", False))
            emit("delta", "已回测")
            if sections:
                report = json.dumps(dict(symbol="600519.SH", sections=sections))
                emit("evidence", runtime._receipt(dict(content=[dict(type="text", text=report)]), "600519.SH"))

        self.app.state.chat.run = run
        sid = self.api.post("/api/sessions", json=dict(title="验证")).json()["id"]
        path = "/api/sessions/" + sid
        for i, (sections, expected) in enumerate([
            ({}, False),
            (dict(quote=dict(status="ok")), False),
            (dict(backtest=dict(status="unavailable")), False),
            (dict(backtest=dict(status="ok", source="synthetic")), False),
            (dict(backtest=dict(status="ok", source="tencent")), True),
        ]):
            body = dict(message="回测 three-down v1 600519.SH 2025-01-06 至 2025-01-17", request_id=str(i))
            self.api.post(path + "/turns", json=body).raise_for_status()
            self.api.get(path + "/events")
            task = self.api.get(path + "/task").json()["task"]
            self.assertNotIn("strategy", task)
            self.assertIs(task["backtested"], expected)
            self.assertEqual(task["step"] == len(task["steps"]), expected)

    def test_requested_benchmark_cannot_be_overwritten(self):
        real = experiments.prepare({"id":"task"},"组合回测 连跌3日买入 持有5日卖出 基准中证500")
        self.assertEqual(real["benchmark"], "000905.SH")
        self.assertFalse(real.get("preflight_id"))
        self.assertFalse(real.get("summary"))
        duplicate = experiments.prepare({"id":"t"},"组合回测 连跌3日买入 持有5日卖出 基准沪深300 基准沪深300")
        self.assertFalse(duplicate.get("preflight_id"))
        self.assertIn("唯一基准", str(duplicate["gaps"]))

    def test_forbidden_role_does_not_issue_queries(self):
        self.app.state.chat.run = self.fail
        key = self.api.post("/api/sessions",json=dict(title="角色",agent_id="valuation")).json()["id"]
        r = self.api.post("/api/sessions/"+key+"/turns",
                          json=dict(request_id="x",message="预览策略 600519.SH 2025-01-06 至 2025-01-17 连续下跌3天买入，持有5天卖出"))
        self.assertEqual(r.status_code,400)
        self.assertFalse(self.store.all("turns"))

    @patch("equity_agent_lab.market.get_history", side_effect=AssertionError)
    def test_old_sample_requests_never_execute_or_return_results(self, _fetch):
        for scope in ("单股", "组合"):
            result = self.api.post("/api/tasks/strategy-preview", json=dict(
                message=f"用合成样本{scope}回测连跌3天买入，持有5天卖出")).json()
            self.assertFalse(result["executed"])
            self.assertIsNone(result["summary"])
            self.assertNotIn("preflight_id", result)
            self.assertIn("仅支持真实行情", str(result["gaps"]))
        self.assertFalse(self.store.all("lab"))
        self.assertFalse((self.root/"results").exists())
