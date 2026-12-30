import asyncio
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
        key=self.api.post("/api/sessions",json={"title": "实验"}).json()["id"]
        path="/api/sessions/"+key
        request={"message": "预览策略 600519.SH 2025-01-06 至 2025-01-17 连续下跌3天买入，持有5天卖出","request_id": "a"}
        before=strategies(self.store)
        for _ in range(2):
            self.api.post(path+"/turns",json=request).raise_for_status()
            self.api.get(path+"/events")
        result=self.api.get(path+"/task").json()["task"]["strategy"]
        self.assertEqual(result["source"],"online")
        self.assertEqual(result["gaps"], [])
        self.assertFalse(result["executed"])
        self.assertIsNone(result["summary"])
        offline = self.api.post("/api/tasks/strategy-preview",json={"message": request["message"]}).json()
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
                call = {"name": "eal_stock_backtest", "callId": "id", "arguments": json.dumps(ask)}
                reply = {"message": {"toolCallId": "id", "content": [{"type": "text", "text": report}]}}
                for kind, data in (("tool/call", call), ("tool/result", reply)):
                    client.event({"sessionId": "active", "event": {"type": kind, "data": data}})

        self.app.state.chat.run = run
        sid = self.api.post("/api/sessions", json={"title": "验证"}).json()["id"]
        path = "/api/sessions/" + sid
        spec = {"status": "ok", "source": "tencent", "name": "three-down", "version": 1,
                "strategy_id": strategy_key("three-down", 1), "start": "2025-01-06", "end": "2025-01-17"}
        for i, (sections, expected) in enumerate([
            ({}, False),
            ({"quote": {"status": "ok"}}, False),
            ({"backtest": {"status": "unavailable"}}, False),
            ({"backtest": {"status": "ok", "source": "synthetic"}}, False),
            ({"backtest": {"status": "ok", "source": "tencent"}}, False),
            ({"backtest": dict(spec, symbol="000001.SZ")}, False),
            ({"backtest": dict(spec, name="one-down")}, False),
            ({"backtest": dict(spec, strategy_id="a"*64)}, False),
            ({"backtest": dict(spec, version=2)}, False),
            ({"backtest": dict(spec, end="2025-01-20")}, False),
            ({"backtest": dict(spec, start="2025-01-07")}, False),
            ({"backtest": spec}, True),
        ]):
            body = {"message": "用已有策略 three-down v1 回测贵州茅台（600519.SH），区间为 2025-01-06 至 2025-01-17，核对成交和费用。",
                    "request_id": str(i)}
            self.api.post(path + "/turns", json=body).raise_for_status()
            self.api.get(path + "/events")
            task = self.api.get(path + "/task").json()["task"]
            self.assertNotIn("strategy", task)
            self.assertIs(task["backtested"], expected)
            self.assertEqual(task["step"] == len(task["steps"]), expected)

    def test_failed_receipt_verification_does_not_block_the_next_turn(self):
        async def run(message, resume, emit, approve):
            emit("delta", "回测答复")

        self.app.state.chat.run = run
        for exc in (FileNotFoundError("private"), KeyError("private")):
            sid = self.api.post("/api/sessions", json={"title": "验证"}).json()["id"]
            path = "/api/sessions/" + sid
            request = {"message": "回测 three-down v1 600519.SH 2025-01-06 至 2025-01-17", "request_id": "a"}
            with patch.object(experiments, "confirmed_backtest", side_effect=exc):
                self.api.post(path + "/turns", json=request).raise_for_status()
                # Inspect the task before reading the stream, which used to wait forever.
                self.api.portal.call(asyncio.sleep, 0)
                self.assertIsNone(self.app.state.chat.streams[sid].active)
            events = self.api.get(path + "/events").text
            self.assertTrue(json.loads(events.splitlines()[-1])["progress_error"])
            self.assertNotIn("private", events)
            task = self.api.get(path + "/task").json()["task"]
            self.assertEqual(task["status"], "done")
            self.assertFalse(task["backtested"])
            self.assertLess(task["step"], len(task["steps"]))
            self.api.post(path + "/turns", json={"message": "继续", "request_id": "b"}).raise_for_status()
            self.api.get(path + "/events").raise_for_status()

    def test_first_backtest_accepts_bundled_strategy_without_seeding_database(self):
        from tempfile import TemporaryDirectory

        from equity_agent_lab.workbench.store import Store
        with TemporaryDirectory() as root:
            empty = Store(root)
            receipt = {"symbol": "600519.SH", "backtest": {
                "strategy_id": strategy_key("three-down", 1), "start": "2025-01-06", "end": "2025-01-17"}}
            text = "回测 three-down v1 600519 2025-01-06 至 2025-01-17"
            self.assertTrue(experiments.confirmed_backtest(empty, text, None, [receipt]))
            self.assertFalse(experiments.confirmed_backtest(empty, text.replace("v1", "v2"), None, [receipt]))
            self.assertEqual(empty.all("strategies"), [])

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
        for reference in ("这条策略", "当前版本", "当前策略版本", "这个版本", "此版本", "这一版", "这个版本的策略",
                          "这个版本 v1", "当前版本的A股贵州茅台"):
            message = text.replace("three-down v1", reference)
            self.assertTrue(experiments.confirmed_backtest(self.store, message, context, evidence), reference)
            self.assertFalse(experiments.confirmed_backtest(self.store, message, None, evidence), reference)
        for reference in ("one-down v1", "three-down 最新版", "当前版本 v2", "换成不存在的策略 other-down v1",
                          "other-down", "换成未知策略", "未保存的均线策略 v1", "three-down v1 和 abc-new v1 分别",
                          "three-down 和 abc-new", "three-down v1 和均线 v1", "three-down v1 与未知策略比较", "换成“新策略”", "这个版本和另一个版本"):
            self.assertFalse(experiments.confirmed_backtest(
                self.store, text.replace("three-down v1", reference), context, evidence), reference)

    def test_workbench_shortcut_and_strategy_context_match_only_the_requested_asset(self):
        key = strategy_key("three-down", 1)
        evidence = [{"symbol": "600519.SH", "backtest": {
            "strategy_id": key, "start": "2025-01-06", "end": "2025-02-28"}}]
        shortcut = "用已有策略 three-down v1 回测贵州茅台（600519.SH），区间为 2025-01-06 至 2025-02-28，核对成交和费用。"
        for context in (None, {"kind": "strategy", "id": key}):
            for query, expected in [
                (shortcut, True),
                (shortcut.replace("已有策略 three-down v1", "这个版本"), bool(context)),
                (shortcut.replace("three-down v1", "three-down v2"), False),
                (shortcut.replace("three-down v1", "three-down v1 和未知均线"), False),
                (shortcut.replace("600519.SH", "600519.SH、000001.SZ"), False),
                (shortcut.replace("600519.SH", "000001.SZ"), False),
                (shortcut.replace("three-down v1", "other-down v1"), False),
                ("用 three-down v1 对 600519.SH 做一次回测 2025-01-06 至 2025-02-28", True),
                ("600519.SH，使用 three-down v1 回测 2025-01-06 至 2025-02-28", True),
                ("请再用 three-down v1 回测 600519.SH 2025-01-06 至 2025-02-28", True),
                (shortcut.replace("成交和费用", "交易费用以及佣金"), True),
                ("请帮我用 three-down v1 跑一下回测 600519.SH 2025-01-06 至 2025-02-28，输出收益和费用", True),
            ]:
                with self.subTest(query=query, context=context):
                    self.assertEqual(experiments.confirmed_backtest(
                        self.store, query, context, evidence), expected)

    def test_reference_must_cover_the_whole_strategy_name_but_not_the_output_format(self):
        from equity_agent_lab.workbench.strategies import create_strategy
        template = strategies(self.store)[0]
        for name, accepted, rejected in (
            ("three-down", ["用 three-down v1 回测A股贵州茅台", "用 three-down v1 回测，输出CSV",
                            "回测当前版本，并展示前3笔交易", "回测这条策略，展示过去5笔交易"],
             ["不是当前版本，换成未知均线策略回测", "回测 three-down v1 和 未知均线", "用这个版本改成未知均线策略回测",
              "用 three-down v1 回测，再回测 abc-new", "回测 three-down v1，以及 abc-new",
              "用当前版本回测、再回测未知策略", "用当前版本并对比双均线回测", "用这个版本回测、对比其他策略",
              "用 three-down v1，abc-new 分别回测", "用 three-down v1 回测，再用未知均线回测",
              "用 three-down v1，接着用 abc-new 回测", "用 three-down v1，然后使用未知均线回测",
              "用 three-down v1，下一步采用未知均线回测",
              "用当前版本回测，改用未知策略", "回测当前版本，另一个策略也要做对比"]),
            ("均线", ["用均线回测", "回测均线第1版"],
             ["用双均线 v1 回测", "用均线金叉回测", "用另一条均线策略回测", "回测 均线 v1 和 双均线"]),
        ):
            if name == "均线":
                create_strategy(self.store, {**{k: v for k, v in template.items() if k != "id"}, "name": name})
            key = strategy_key(name, 1)
            context = {"kind": "strategy", "id": key}
            evidence = [{"symbol": "600519.SH", "backtest": {
                "strategy_id": key, "start": "2025-01-06", "end": "2025-01-17"}}]
            for phrase in accepted + rejected:
                with self.subTest(phrase=phrase):
                    message = phrase + " 600519.SH 2025-01-06 至 2025-01-17"
                    self.assertEqual(experiments.confirmed_backtest(
                        self.store, message, context, evidence), phrase in accepted)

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
        key = self.api.post("/api/sessions",json={"title": "角色","agent_id": "valuation"}).json()["id"]
        r = self.api.post("/api/sessions/"+key+"/turns",
                          json={"request_id": "x","message": "预览策略 600519.SH 2025-01-06 至 2025-01-17 连续下跌3天买入，持有5天卖出"})
        self.assertEqual(r.status_code,400)
        self.assertFalse(self.store.all("turns"))

    @patch("equity_agent_lab.market.get_history", side_effect=AssertionError)
    def test_old_sample_requests_never_execute_or_return_results(self, _fetch):
        for scope in ("单股", "组合"):
            result = self.api.post("/api/tasks/strategy-preview", json={
                "message": f"用合成样本{scope}回测连跌3天买入，持有5天卖出"}).json()
            self.assertFalse(result["executed"])
            self.assertIsNone(result["summary"])
            self.assertNotIn("preflight_id", result)
            self.assertIn("仅支持真实行情", str(result["gaps"]))
        self.assertFalse(self.store.all("lab"))
        self.assertFalse((self.root / "data/results").exists())
