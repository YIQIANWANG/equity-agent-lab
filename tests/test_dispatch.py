"""Exercise real session/turn endpoints with isolated role and planner outputs."""
import asyncio
import json
import time
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab.workbench import dispatch, experiments, runtime, tasks


class DispatchTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.calls = []
        self.names = ["financial-analysis", "risk-review"]
        self.chat = self.app.state.chat
        self.chat.run = self.runner
        self.create()

    def create(self, **kwargs):
        result = self.api.post("/api/sessions", json={"title": "分派验证", "auto_dispatch": True, **kwargs})
        result.raise_for_status()
        self.key = result.json()["id"]
        self.path = "/api/sessions/" + self.key

    async def runner(self, message, resume, emit, approve):
        name = emit.agent_id
        self.calls.append((name, message, resume, getattr(emit, "limits", None)))
        emit.activity(model=True)
        emit("session", "private-" + str(name))
        if name is None:
            self.assertIsNone(resume)
            self.assertFalse(await approve("records"))
            emit("delta", json.dumps({"agents": self.names}))
        elif name == "risk-review":
            emit.activity(tool=True)
            emit("tool", "records")
            emit("evidence", {"symbol": "600519.SH", "rows": [{"state": "ok", "text": "核对日期"}]})
            emit("delta", "内部反证" + "A" * 2000)
        else:
            emit("delta", "最终答复")

    def post(self, message, turn="first", **params):
        return self.api.post(self.path + "/turns", json=dict(message=message, request_id=turn, **params))

    def run_turn(self, message, turn="first", **params):
        self.post(message, turn, **params).raise_for_status()
        output = [json.loads(line) for line in self.api.get(self.path + "/events").text.splitlines()]
        self.assertEqual(output[-1]["type"], "done", output[-1])
        return output, self.api.get(self.path + "/task").json()["task"]

    def test_shortcut_names_and_specialist_scope(self):
        roles = self.api.get("/api/agents").json()["items"]
        self.assertEqual([x["label"] for x in roles], [
            "投研助手", "行业分析", "财务分析", "风险分析", "估值分析", "个股分析", "策略分析"])
        for query, label, kind in [
            ("整理这份财报和行业研究材料，形成研究提纲", "投研助手", "question"),
            ("整理这份研究报告", "投研助手", "question"),
            ("分析贵州茅台的净利润和ROE", "财务分析", "question"),
            ("分析白酒行业的竞争格局", "行业分析", "question"),
            ("帮我分析茅台风险", "风险分析", "question"),
            ("分析贵州茅台近期的经营变化和股价走势", "个股分析", "company"),
            ("分析贵州茅台的估值", "估值分析", "question"),
            ("分析贵州茅台的现金流折现估值", "估值分析", "question"),
            ("分析贵州茅台的基本面，并附上当前PE作为背景", "个股分析", "company"),
            ("茅台PE是多少", "估值分析", "question"),
            ("茅台PB多少", "估值分析", "question"),
            ("回测已有策略", "策略分析", "strategy"),
        ]:
            with self.subTest(query=query):
                plan = self.api.post("/api/tasks/preview", json={"message": query}).json()
                self.assertEqual(plan["kind"], kind)
                self.assertEqual([role["label"] for role in plan["dispatch"]], [label])
        mixed = self.api.post("/api/tasks/preview", json={"message": "全面分析贵州茅台基本面并估算合理价值"}).json()
        self.assertEqual([r["label"] for r in mixed["dispatch"]], ["投研助手", "个股分析", "估值分析"])
        self.assertFalse(self.calls)

    def test_assistant_owns_auto_sessions_and_shortcuts_apply_once(self):
        for name in dispatch.roster():
            with self.subTest(name=name):
                self.create(agent_id=name)
                self.assertEqual(self.store.get("sessions", self.key)["agent_id"], dispatch.ROOT)
                body = {"message": "请核对资料", "preferred_agent": name}
                plan = self.api.post("/api/tasks/preview", json=body).json()
                self.assertEqual(plan["dispatch"][0]["id"], name)
                self.names = [name]
                _, task = self.run_turn(**body)
                self.assertEqual([a["id"] for a in task["dispatch"]], [name])
                self.assertEqual(self.calls[-1][0], name)
                self.names = ["valuation"]
                self.run_turn("接着讲讲价格是否合理", "again")
                self.assertEqual(self.calls[-1][0], "valuation")

    def test_actual_experts_join_then_primary_with_separate_context_and_shared_limits(self):
        question = "现金流是否可信，给出反证"
        self.names.append("industry-research")
        output, task = self.run_turn(question)
        self.assertEqual([c[0] for c in self.calls], [None, "financial-analysis", "risk-review", "industry-research", dispatch.ROOT])
        self.assertEqual([c[3] for c in self.calls], [None, (4, 6), (4, 6), (4, 6), (8, 23)])
        self.assertEqual(task["model_calls"], 5)
        self.assertEqual(task["tool_calls"], 1)
        self.assertEqual(task["symbol"], "600519.SH")
        self.assertEqual([e["text"] for e in output if e["type"] == "delta"], ["最终答复"])
        self.assertIn("内部反证", self.calls[-1][1])
        self.assertNotIn("内部反证", self.calls[-2][1])
        self.assertNotIn("A" * 1601, self.calls[-1][1])
        self.assertNotIn("内部反证", str(output))
        self.assertNotIn(question, str(self.store.all("turns")))
        self.assertEqual(self.store.get("sessions", self.key)["resume"], "private-investment-assistant")
        self.post(question).raise_for_status()
        self.assertEqual(len(self.calls), 5)
        self.assertEqual(self.post(question, preferred_agent="valuation").status_code, 409)
        self.names = ["financial-analysis"]
        self.run_turn("再查一遍", "two")
        self.assertEqual(self.calls[-1][2], "private-investment-assistant")
        self.names = ["valuation"]
        self.run_turn("它现在贵吗", "three")
        self.assertIsNone(self.calls[-1][2])
        self.assertIn("再查一遍", self.calls[-1][1])
        self.assertNotIn("内部反证", self.calls[-1][1])
        self.assertIn("最终答复", self.calls[-1][1])

    def test_bad_plan_cannot_load_arbitrary_presets(self):
        for i, invalid in enumerate([[], ["unknown"], ["valuation"] * 2, [None],
                                     list(dispatch.roster())[:4], [{"id": "risk-review"}]]):
            self.names = invalid
            output, task = self.run_turn("对比最近两年的财报表现", str(i))
            self.assertEqual(task["dispatch"], [{"id": "financial-analysis", "label": "财务分析"}])
            self.assertIn("本地规则匹配", str(output))
        self.assertEqual(self.post("再查", preferred_agent="unknown").status_code, 400)
        self.assertEqual(self.api.post("/api/tasks/preview", json={
            "message": "再查", "preferred_agent": "unknown"}).status_code, 400)

    def test_mandatory_scopes_and_old_manual_bindings(self):
        _, item = self.run_turn("只看贵州茅台现价，不要分析")
        self.assertEqual(item["kind"], "quote")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][0], "equity-research")
        self.run_turn("预览策略，连续下跌三天买入", "draft")
        self.assertEqual(self.calls[-1][0], "strategy-research")
        self.assertEqual(len(self.calls), 2)
        self.create(agent_id="financial-analysis", auto_dispatch=False)
        self.assertEqual(self.post("回测已有策略").status_code, 400)
        self.assertEqual(self.post("查询", preferred_agent="valuation").status_code, 400)
        self.assertEqual(len(self.calls), 2)

    def test_failed_primary_switch_preserves_last_successful_resume(self):
        self.names = ["financial-analysis"]
        self.run_turn("读一下现金流量表")
        async def fail(message, resume, emit, approve):
            if emit.agent_id == "valuation":
                emit("session", "incomplete-role")
                raise RuntimeError("failed")
            await self.runner(message, resume, emit, approve)
        self.chat.run = fail
        self.names = ["valuation"]
        self.post("估值呢", "bad").raise_for_status()
        last = self.api.get(self.path + "/events").text.splitlines()[-1]
        self.assertEqual(json.loads(last)["type"], "error")
        row = self.store.get("sessions", self.key)
        self.assertEqual((row["resume_agent"], row["resume"]), ("financial-analysis", "private-financial-analysis"))
        self.names = ["financial-analysis"]
        self.run_turn("接着看报表", "next")
        self.assertEqual(self.calls[-1][2], "private-financial-analysis")
        self.assertNotIn("估值呢", self.calls[-1][1])

    def test_helper_failure_is_explicit_and_no_raw_failure_data_is_forwarded(self):
        async def fail(message, resume, emit, approve):
            if emit.agent_id == "risk-review":
                emit("delta", "无效的中间答复")
                raise RuntimeError("private-details")
            await self.runner(message, resume, emit, approve)
        self.chat.run = fail
        output, _ = self.run_turn("请核对")
        self.assertIn("未取得协作结果", self.calls[-1][1])
        self.assertNotIn("无效的中间答复", str(output) + self.calls[-1][1])
        self.assertNotIn("private-details", str(output) + self.calls[-1][1])

    def test_cancel_pending_worker_ends_entire_dispatch(self):
        async def wait(message, resume, emit, approve):
            if emit.agent_id == "risk-review":
                await approve("records")
                await asyncio.sleep(5)
            else:
                await self.runner(message, resume, emit, approve)
        self.chat.run = wait
        self.names = ["risk-review", "financial-analysis"]
        self.post("复核风险和财务").raise_for_status()
        for _ in range(100):
            if self.chat.streams[self.key].pending:
                break
            time.sleep(.01)
        self.assertTrue(self.chat.streams[self.key].pending)
        self.api.post(self.path + "/cancel", json={"turn": "first"}).raise_for_status()
        output = self.api.get(self.path + "/events").text.splitlines()
        self.assertEqual(json.loads(output[-1])["type"], "cancelled")
        self.assertIsNone(self.chat.streams[self.key].pending)
        self.assertEqual(len(self.calls), 1)

    def test_preset_wiring_and_metering_under_real_route_factory(self):
        calls = []
        async def sdk(prompt, resume, emit, approve, **options):
            calls.append(options)
            emit("usage", {"input_tokens": 1, "output_tokens": 1})
            await self.runner(prompt, resume, emit, approve)
            counts = {"input_tokens": 10, "output_tokens": 2, "cache_read_tokens": 3,
                      "cache_write_tokens": 2, "uncached_input_tokens": 5}
            emit("usage", dict(counts, attempts=[dict(counts, status="done", step=1, retry=0)]))

        self.chat.run = None
        (self.root / "data/desktop-gpt.json").write_text(json.dumps(
            {"id": "gpt-fixture", "contextWindow": 8192, "maxTokens": 1024}))
        from equity_agent_lab.workbench.models import Catalog
        self.chat.catalog = Catalog(self.store)
        self.create()
        with patch.object(runtime, "run", sdk):
            output, _ = self.run_turn("两年报表和反证", preferred_agent="financial-analysis")
        self.assertTrue(calls[0]["review"])
        self.assertNotIn("agent_id", calls[0])
        self.assertEqual([k["agent_id"] for k in calls[1:]], ["risk-review", "financial-analysis"])
        self.assertEqual(len({k["gpt"]["id"] for k in calls}), 1)
        usage = output[-1]["usage"]
        self.assertEqual((usage["input_tokens"], usage["output_tokens"], usage["cache_read_tokens"]), (30, 6, 9))
        self.assertEqual(len(usage["attempts"]), 3)
        self.assertEqual(len(self.store.all("usage")), 1)
        self.assertIsNone(runtime.combined_usage([usage, {}])["input_tokens"])

    def test_multi_intent_quotes_go_through_semantic_routing(self):
        for i, query in enumerate(["查询上周的行情", "茅台股价高不高", "看看茅台的股价和最近两年年报，核对营收和现金流", "查贵州茅台最新价，再看市盈率贵不贵",
                                   "只查茅台历史行情走势", "只想看看这只股票的行情和风险点",
                                   "比较白酒行业，分析茅台和五粮液的市盈率", "分析 600519.SH、000858.SZ 的差异"]):
            self.assertEqual(tasks.plan(query)["kind"], "question")
            self.calls.clear()
            self.run_turn(query, str(i))
            self.assertIsNone(self.calls[0][0])
            self.assertEqual(self.calls[-1][0], dispatch.ROOT)

    def test_role_resume_only_adds_missed_completed_turns(self):
        root = dispatch.ROOT
        turns = [("请记住代号青竹，门槛 17%", root), ("核对现金流", "financial-analysis"),
                 ("估值呢", "valuation"), ("门槛改为 19%，再看净利润", "financial-analysis"),
                 ("复述前面商定的代号和门槛", root), ("再详细些", root)]
        for i, (message, name) in enumerate(turns):
            _, task = self.run_turn(message, str(i))
            self.assertEqual([r["id"] for r in task["dispatch"]], [name])
            self.assertEqual(task["model_calls"], 1)
        self.assertEqual([c[2] for c in self.calls], [
            None, None, None, "private-financial-analysis", "private-investment-assistant",
            "private-investment-assistant"])
        self.assertIn("青竹", self.calls[2][1])
        self.assertIn("估值呢", self.calls[3][1])
        self.assertNotIn("核对现金流", self.calls[3][1])
        self.assertIn("19%", self.calls[4][1])
        self.assertNotIn("会话摘录", self.calls[5][1])
        row = self.store.get("sessions", self.key)
        self.assertNotIn("青竹", str(row))
        self.assertNotIn("private-", str(self.chat.describe(row)))
        self.create()
        self.run_turn("继续")
        self.assertIsNone(self.calls[-1][2])
        self.assertNotIn("会话摘录", self.calls[-1][1])

    def test_tool_free_answer_uses_role_without_mutating_resume(self):
        self.run_turn("财报口径")
        self.run_turn("不调用工具，比较财务和估值", "free", preferred_agent="valuation")
        name, text, resume, limits = self.calls[-1]
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(name, "valuation")
        self.assertIsNone(resume)
        self.assertIsNone(limits)
        self.assertTrue(text.startswith("投研评审：只读问答 · 估值分析"))
        self.assertIn("财报口径", text)
        row = self.store.get("sessions", self.key)
        self.assertEqual(set(row["role_sessions"]), {"financial-analysis"})
        self.run_turn("再看财务", "third")
        self.assertEqual(self.calls[-1][2], "private-financial-analysis")
        self.assertIn("比较财务和估值", self.calls[-1][1])
        self.assertNotIn("财报口径", self.calls[-1][1])

    def test_context_bounded_no_tools_or_incomplete_content(self):
        events = []
        for turn in range(20):
            for kind, value in [("user", f"第{turn}问" + "甲" * 3000), ("delta", "中间数据"),
                                ("tool", "内部调用"), ("evidence", "内部证据"),
                                ("delta", "乙" * 4000 + "更正"), ("done", "成功")]:
                events.append({"turn": str(turn), "type": kind, "text": value})
        events.extend([{"turn": "failed", "type": t, "text": "失败消息"} for t in ["user", "delta", "error"]])
        context = dispatch.recent(events)
        self.assertEqual([item["question"].split("问")[0] for item in context], ["第0", "第16", "第17", "第18", "第19"])
        self.assertLess(len(json.dumps(context, ensure_ascii=False)), 3100)
        self.assertTrue(all(t["answer"].endswith("更正") for t in context))
        self.assertNotRegex(str(context), "中间|内部|失败")
        self.assertEqual(dispatch.recent(events, "17"), context[-2:])
        self.assertEqual(dispatch.recent(events, "19"), [])

    def test_root_preference_never_becomes_an_extra_specialist(self):
        self.run_turn("看一下净利润", preferred_agent=dispatch.ROOT)
        self.assertEqual([c[0] for c in self.calls], ["financial-analysis"])
        self.names = [dispatch.ROOT, "financial-analysis", "valuation"]
        self.run_turn("财务和估值一起看", "two")
        self.assertEqual([c[0] for c in self.calls[1:]], [None, "financial-analysis", "valuation", dispatch.ROOT])
        self.assertIsNone(self.calls[2][2])

    def test_explicit_no_tools_overrides_other_intents_and_fixed_roles(self):
        for index, message in enumerate(["禁止联网，帮我分析贵州茅台", "不要调用工具，解释策略是什么",
                                         "不要调用工具，解读我的跟踪计划", "不要使用工具，预览策略，连续下跌三天买入",
                                         "不调用任何工具，只查600519现价", "请勿联网，分析贵州茅台",
                                         "请勿调用任何工具，对比行业", "请别再使用外部工具，解释策略"]):
            plan = self.api.post("/api/tasks/preview", json={"message": message}).json()
            self.assertEqual((plan["kind"], plan["tool_limit"]), ("question", 0))
            _, task = self.run_turn(message, str(index))
            self.assertEqual((task["kind"], task["tool_limit"], task["model_calls"]), ("question", 0, 1))
            self.assertEqual(plan["dispatch"], task["dispatch"])
            self.assertTrue(self.calls[-1][1].startswith("投研评审：只读问答"))
            self.assertNotIn("任务边界", self.calls[-1][1])
        self.assertFalse(self.chat.experiments)
        self.assertNotIn("resume", self.store.get("sessions", self.key))
        self.create(auto_dispatch=False, agent_id="financial-analysis")
        self.run_turn("不要联网，只解释回测的概念")
        self.assertTrue(self.calls[-1][1].startswith("投研评审：只读问答 · 财务分析"))

    def test_fixed_role_recovers_intervening_isolated_turn_once(self):
        self.create(auto_dispatch=False, agent_id="financial-analysis")
        captured = []

        async def fixed(message, resume, emit, approve):
            captured.append((message, resume))
            emit("session", "isolated" if message.startswith("投研评审：") else "fixed")
            emit("delta", "已收到")

        self.chat.run = fixed
        for i, message in enumerate(["列出问题", "不要调用工具，记住代号竹子", "刚才代号是什么", "继续"]):
            self.run_turn(message, str(i))
        self.assertEqual([resume for _, resume in captured], [None, None, "fixed", "fixed"])
        self.assertIn("列出问题", captured[1][0])
        self.assertIn("代号竹子", captured[2][0])
        self.assertNotIn("列出问题", captured[2][0])
        self.assertNotIn("会话摘录", captured[3][0])

    def test_upgrade_preserves_legacy_binding_when_first_turn_switches(self):
        old = self.store.get("sessions", self.key)
        self.store.put("sessions", self.key, dict(old, resume="prior", resume_agent="valuation"), old["rev"])
        self.run_turn("看一下财报")
        self.run_turn("再看看估值", "next")
        self.assertEqual(self.calls[-1][2], "prior")
        self.assertIn("看一下财报", self.calls[-1][1])

    def test_misclassified_questions_do_not_reduce_permissions(self):
        for message in ["分析这只股票最近行情和基本面", "分析两只股票的行情和风险", "不要只看现价，要分析财务"]:
            self.assertNotEqual(tasks.plan(message)["kind"], "quote")
        for message in ["请分析这只股票行情并回测策略", "回测按每日收盘价判断的策略"]:
            self.assertEqual(tasks.plan(message)["kind"], "strategy")
        self.assertFalse(experiments.explicit_draft("回测已有策略 three-down v1 的买入卖出情况"))
        self.assertTrue(experiments.explicit_draft("新建策略，连续下跌三天买入"))
