import json
from unittest.mock import patch

from lab_case import ServiceCase
from equity_agent_lab.backtest.strategy import strategy_key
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
                code = sections.get("backtest", {}).get("symbol", "600519.SH")
                report = json.dumps({"symbol": code, "sections": sections})
                client = runtime._Client(None, "active", emit, None)
                ask = {"symbol": code, "strategy_id": spec["strategy_id"], "start": spec["start"], "end": spec["end"]}
                call = {"name": "mcp__equity-lab__stock_backtest", "callId": "id", "arguments": json.dumps(ask)}
                reply = {"message": {"toolCallId": "id", "content": [dict(type="text", text=report)]}}
                for kind, data in (("tool/call", call), ("tool/result", reply)):
                    client.event({"sessionId": "active", "event": {"type": kind, "data": data}})

        self.app.state.chat.run = run
        sid = self.api.post("/api/sessions", json=dict(title="验证")).json()["id"]
        path = "/api/sessions/" + sid
        spec = {"status": "ok", "source": "tencent", "name": "three-down", "version": 1,
                "strategy_id": strategy_key("three-down", 1), "start": "2025-01-06", "end": "2025-01-17"}
        for i, (sections, expected) in enumerate([
            ({}, False),
            (dict(quote=dict(status="ok")), False),
            (dict(backtest=dict(status="unavailable")), False),
            (dict(backtest=dict(status="ok", source="synthetic")), False),
            ({"backtest": {"status": "ok", "source": "tencent"}}, False),
            ({"backtest": dict(spec, symbol="000001.SZ")}, False),
            ({"backtest": dict(spec, name="one-down")}, False),
            ({"backtest": dict(spec, strategy_id="a"*64)}, False),
            ({"backtest": dict(spec, version=2)}, False),
            ({"backtest": dict(spec, end="2025-01-20")}, False),
            ({"backtest": dict(spec, start="2025-01-07")}, False),
            ({"backtest": spec}, True),
        ]):
            body = dict(message="回测 three-down v1 600519.SH 2025-01-06 至 2025-01-17", request_id=str(i))
            self.api.post(path + "/turns", json=body).raise_for_status()
            self.api.get(path + "/events")
            task = self.api.get(path + "/task").json()["task"]
            self.assertNotIn("strategy", task)
            self.assertIs(task["backtested"], expected)
            self.assertEqual(task["step"] == len(task["steps"]), expected)

    def test_backtest_requires_one_matching_symbol_strategy_and_window(self):
        strategies(self.store)
        key = strategy_key("three-down", 1)
        window = {"strategy_id": key, "start": "2025-01-04", "end": "2025-01-17"}
        result = dict(window, name="three-down", version=1, source="eastmoney", status="ok",
                      start="2025-01-06", requested_start="2025-01-04", requested_end="2025-01-17")
        binding = runtime._backtest(result, window)
        self.assertEqual(binding, window)
        evidence = [{"symbol": "600519.SH", "backtest": binding}]
        text = "回测 three-down v1 600519 20250104 至 2025年1月17日"
        for version in ("第一版", "第1版", "版本：1", "版本号=v1", "version 1"):
            self.assertTrue(experiments.confirmed_backtest(
                self.store, text.replace("v1", version), None, evidence), version)
        for version in ("第二版", "第2版", "版本：2", "版本=2", "v1.2", "第十一版", "1.1版", "新版", "版本未知", "v1 第2版"):
            self.assertFalse(experiments.confirmed_backtest(
                self.store, text.replace("v1", version), None, evidence), version)
        for altered in ("three-down v2", "one-down v1", "three-down v1 和 one-down v1",
                        "未知策略", "three-down v1 000001.SZ"):
            self.assertFalse(experiments.confirmed_backtest(
                self.store, text.replace("three-down v1", altered), None, evidence))
        for old, new in (("600519", ""), ("20250104", "20250106"), ("2025年1月17日", "")):
            self.assertFalse(experiments.confirmed_backtest(self.store, text.replace(old, new), None, evidence))
        self.assertTrue(experiments.confirmed_backtest(self.store, text, None, evidence))
        context = {"kind": "strategy", "id": key}
        self.assertTrue(experiments.confirmed_backtest(
            self.store, text.replace("three-down v1", "这条策略"), context, evidence))
        self.assertFalse(experiments.confirmed_backtest(
            self.store, text.replace("three-down v1", "one-down v1"), context, evidence))

    def test_collaborator_receipt_for_other_symbol_does_not_complete_task(self):
        calls = []
        async def run(message, resume, emit, approve):
            calls.append(emit.agent_id)
            if emit.agent_id is None:
                emit("delta", json.dumps({"agents": ["strategy-research", "risk-review"]}))
                return
            if emit.agent_id == "risk-review":
                emit("evidence", {"symbol": "000001.SZ", "rows": [{"state": "ok", "text": "历史回测"}],
                    "backtest": {"strategy_id": strategy_key("three-down", 1), "start": "2025-01-06", "end": "2025-01-17"}})
            emit("delta", "已回测")

        self.app.state.chat.run = run
        sid = self.api.post("/api/sessions", json={"title": "协作验证", "auto_dispatch": True}).json()["id"]
        path = "/api/sessions/" + sid
        body = {"message": "回测 three-down v1 600519.SH 2025-01-06 至 2025-01-17 并协作分析风险", "request_id": "r"}
        self.api.post(path + "/turns", json=body).raise_for_status()
        self.api.get(path + "/events")
        task = self.api.get(path + "/task").json()["task"]
        self.assertIn("risk-review", calls)
        self.assertEqual(task["symbol"], "600519.SH")
        self.assertFalse(task["backtested"])
        self.assertLess(task["step"], len(task["steps"]))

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
