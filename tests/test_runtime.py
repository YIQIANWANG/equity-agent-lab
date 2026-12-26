"""Offline DSH protocol tests. No model, real CLI, credentials or host home."""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from equity_agent_lab.workbench.runtime import _Client, run

STUB = r'''
import json, os, sys, time
from pathlib import Path

home = Path(os.environ["DSH_HOME"])
assert home == Path.home() == Path(__file__).parent
assert "SECRET_TOKEN" not in os.environ
assert sys.argv[1:4] == ["--profile", "sdk-preset", "--patch"]
mode = (home / "mode").read_text()
overlay = Path(sys.argv[4]).read_text()
if mode == "wrong-policy":
    assert "equity-probe" in overlay and "mcp-server-equity-lab" not in overlay
    assert not list(Path.cwd().iterdir())
else:
    assert "equity-lab" in overlay
if mode != "no-policy":
    print("EAL_POLICY_READY_V1", file=sys.stderr, flush=True)
(home / "pid").write_text(str(os.getpid()))

def read(method=None):
    obj = json.loads(input())
    assert obj.pop("jsonrpc") == "2.0"
    if method:
        assert obj["method"] == method
    return obj

def send(**obj):
    print(json.dumps(dict(jsonrpc="2.0", **obj)), flush=True)

def reply(req, **result):
    send(id=req["id"], result=result)

def event(kind, data, owner=None):
    send(method="session.event",
         params=dict(sessionId=owner or sid, event=dict(type=kind, data=data)))

hello = read("initialize")
assert hello["params"] == dict(cwd=os.getcwd(), provider="test-provider",
                               model="test-model", approvalRequests=True)
print("private-stderr", file=sys.stderr)
if mode == "invalid":
    print("private-frame")
    sys.exit()
if mode == "eof":
    sys.exit()
if mode == "mismatch":
    send(id=9999, result={})
    sys.exit()
reply(hello, serverInfo=dict(name="wrong" if mode == "identity" else "deepseek-harness-sdk-runtime"))
if mode in ("resume", "missing"):
    restore = read("session/resume")
    assert restore["params"] == {"sessionId":"existing-session"}
    if mode == "missing":
        send(id=restore["id"], error={"code":-1, "message":"private-restore-error"})
        assert not sys.stdin.read()
        sys.exit()
    reply(restore)
prompt = read("session/prompt")
if mode in ("wrong-policy", "no-policy"):
    (home / "sent").touch()
sid = prompt["params"]["sessionId"]
assert sid == "existing-session" if mode == "resume" else sid.startswith("session-")
assert prompt["params"]["contentBlocks"] == [{"type":"text", "text":"/permission test"}]
reply(prompt, messageId="question")
wait = read("session/wait")
assert wait["params"] == {"sessionId":sid}
if mode == "hang":
    time.sleep(15)
    sys.exit()
event("tool/call", dict(name="mcp__equity-lab__records", arguments="{}"))
event("tool/call", dict(name="private-unknown", arguments="private-arguments"))
event("tool/result", dict(result="private-output"))
event("assistant/message", dict(message=dict(content=[dict(type="text",text="private-other")])), "other")
for name, owner, outcome in [("mcp__equity-lab__records", sid, "allowed-once"),
                             ("mcp__equity-lab__strategies", sid, "rejected"),
                             ("mcp__equity-lab__replay", sid, "rejected"),
                             ("mcp__equity-lab__sample", sid, "rejected"),
                             ("mcp__equity-lab__records", "other", "rejected"),
                             ("mcp__equity-lab__send", sid, "rejected"),
                             ("mcp__foreign__records", sid, "rejected"),
                             ("records", sid, "rejected"), ("bash", sid, "rejected"),
                             ("private\ntool", sid, "rejected")]:
    send(method="approval/request", id="approval", params=dict(sessionId=owner, toolName=name,
                                                             reason="private-approval"))
    assert read() == dict(id="approval", result=dict(outcome=outcome))
event("assistant/message", dict(message=dict(content=[dict(type="text",text="甲乙"),
                                                      dict(type="reasoning",text="private-thinking")]),
                                stream=[dict(type="reasoning-chunks",texts=["private-reasoning"]),
                                        dict(type="text-chunks",texts=["甲","乙"])]))
event("assistant/message", dict(message=dict(content=[dict(type="text",text="丙")]),
                                stream=[dict(type="text-chunks",texts=["private-inconsistent"])]))
if mode != "unfinished":
    event("turn/end", dict(reason=dict(kind="error" if mode=="failed" else "completed",
                                       error="private-turn")))
reply(wait)
reply(read("shutdown"))
sys.exit(1 if mode == "failure-on-exit" else 0)
'''


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).absolute()
        stub = self.home / "fake dsh"
        stub.write_text("#!" + sys.executable + " -B\n" + STUB)
        stub.chmod(0o700)
        env = patch.dict(os.environ, {"EAL_DSH_ENABLED": "1", "EAL_DSH_HOME": str(self.home),
                         "EAL_DSH_PROVIDER": "test-provider", "EAL_DSH_MODEL": "test-model",
                         "EAL_DSH_BIN": str(stub),
                         "SECRET_TOKEN": "private-key", "TMPDIR": str(self.home)}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.events = []
        self.approve = AsyncMock(side_effect=lambda scope: scope.startswith("查看本地研究记录"))

    async def invoke(self, mode, timeout=5):
        (self.home / "mode").write_text(mode)
        resume = "existing-session" if mode in ("resume", "missing") else None
        await run("/permission test", resume, lambda *args: self.events.append(args),
                  self.approve, timeout=timeout)

    async def test_requires_explicit_enable_and_backend_configuration(self):
        with patch("asyncio.create_subprocess_exec") as launch:
            with patch.object(Path, "home", return_value=self.home):
                (self.home / ".dsh").mkdir()
                with patch.dict(os.environ, EAL_DSH_HOME=str(self.home / ".dsh")), \
                        self.assertRaises(RuntimeError):
                    await self.invoke("new")
            for key in ("ENABLED", "PROVIDER", "MODEL", "HOME", "PATCH"):
                with self.subTest(key=key), patch.dict(os.environ, {"EAL_DSH_" + key: "relative"
                                    if key in ("PATCH", "HOME") else ""}), \
                        self.assertRaises(RuntimeError):
                    await self.invoke("new")
            with self.assertRaises(ValueError):
                await run("test", "../another", None, None)
            launch.assert_not_called()

    async def test_new_resume_approval_projection_and_public_chunks(self):
        for mode in ("new", "resume"):
            self.events.clear()
            self.approve.reset_mock()
            await self.invoke(mode)
            kind, sid = self.events[0]
            self.assertEqual(kind, "session")
            self.assertRegex(sid, "^session-[0-9a-f]{32}$" if mode == "new" else "^existing-session$")
            usage = self.events[3][1]
            self.assertIsNone(usage["input_tokens"])
            self.assertIsNone(usage["attempts"][0]["step"])
            self.assertEqual(self.events[1:], [("tool", "mcp__equity-lab__records"),
                                               ("tool", "其他工具"),
                                               ("usage", usage),
                                               ("delta", "甲"),
                                               ("delta", "乙"), ("delta", "丙")])
            self.assertEqual([args.args for args in self.approve.await_args_list],
                             [("查看本地研究记录列表（只读）",),
                              ("查看本地策略版本列表与规则（只读）",)])

    async def test_probe_rejects_custom_prompts_and_resumes_before_launch(self):
        prompt = "不要调用工具。请仅回复 EAL_abc12345"
        with patch("asyncio.create_subprocess_exec") as launch:
            for message, resume in ((prompt + "\n", None), ("研究私人公司", None),
                                    (prompt, "session-abc")):
                with self.assertRaises(ValueError):
                    await run(message, resume, None, None, probe=True)
            launch.assert_not_called()

    async def test_probe_does_not_accept_research_hook_as_ready(self):
        (self.home / "mode").write_text("wrong-policy")
        with self.assertRaises(RuntimeError):
            await run("不要调用工具。请仅回复 EAL_abc12345", None, lambda *args: self.events.append(args),
                      self.approve, timeout=3, probe=True)
        self.assertEqual(self.events, [])
        self.assertFalse((self.home / "sent").exists())
        self.approve.assert_not_awaited()
        self.assert_reaped()

    async def test_protocol_and_turn_failures_are_not_success_or_raw_errors(self):
        for mode in ("invalid", "eof", "mismatch", "identity", "missing",
                     "unfinished", "failed", "failure-on-exit"):
            with self.subTest(mode=mode):
                self.events.clear()
                with self.assertRaisesRegex(RuntimeError, "^DSH 会话运行失败$"):
                    await self.invoke(mode)
                self.assertNotIn("private", repr(self.events))
                if mode == "missing":
                    self.assertEqual(self.events, [])

    def assert_reaped(self):
        pid = int((self.home / "pid").read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    async def test_cancellation_while_waiting_for_approval_reaps_process(self):
        awaiting = asyncio.Event()

        async def hold(name):
            awaiting.set()
            await asyncio.Future()

        self.approve = hold
        task = asyncio.create_task(self.invoke("new"))
        await asyncio.wait_for(awaiting.wait(), 4)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assert_reaped()

    async def test_missing_policy_stops_prompt(self):
        with self.assertRaises(RuntimeError):
            await self.invoke("no-policy", timeout=3)
        self.assertEqual(self.events, [])
        self.assertFalse((self.home / "sent").exists())
        self.assert_reaped()

    async def test_timeout_reaps_process(self):
        with self.assertRaises(RuntimeError):
            await self.invoke("hang", timeout=3)
        self.assert_reaped()


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.client = _Client(None, "active", lambda *row: self.events.append(row), None)

    def event(self, seq, kind, step=1, owner="active", **extra):
        if kind == "assistant/message":
            extra["message"] = {"content": []}
        data = dict(turn=1, step=step, **extra)
        self.client.event({"sessionId": owner, "event": {"seq": seq, "type": kind, "data": data}})

    def check(self, prompt=None, output=None):
        kind, data = self.events[-1]
        self.assertEqual(kind, "usage")
        self.assertEqual((data["input_tokens"], data["output_tokens"], data["cost_usd"]),
                         (prompt, output, None))

    def test_replayed_sequence_is_ignored_before_any_side_effect(self):
        activity = []

        def emit(*row):
            self.events.append(row)

        emit.activity = lambda **data: activity.append(data)
        frames = [
            (0, "step/start", {}),
            (1, "llm/retry-started", {}),
            (2, "tool/call", {"name": "skill", "callId": "s",
                              "arguments": '{"name":"investing-market-data"}'}),
            (3, "tool/result", {"message": {"toolCallId": "s"}}),
            (4, "assistant/message", {"message": {"content": [{"type": "text", "text": "你好"}]},
                                       "usage": {"inputTokens": 6, "outputTokens": 2, "totalTokens": 8}}),
            (5, "turn/end", {"reason": {"kind": "completed"}}),
        ]
        for turn in (1, 2):
            # A reused worker creates a fresh client for each prompt.
            self.client = _Client(None, "active", emit, None)
            self.event(0, "step/start", owner="foreign")
            for _ in range(13):
                for seq, kind, extra in frames:
                    self.client.event({"sessionId": "active", "event": {
                        "seq": seq, "type": kind, "data": dict(turn=turn, step=1, **extra)}})
            self.assertTrue(self.client.completed)
            self.assertEqual(self.events.count(("delta", "你好")), turn)
            self.assertEqual(self.events.count(("tool", "已加载 · investing-market-data")), turn)
            self.assertEqual(sum(row["model"] for row in activity), 2 * turn)
            self.assertEqual(sum(row["tool"] for row in activity), turn)
            self.assertEqual(len(self.client.attempts), 2)
        # A frame without a usable sequence must not mask any other frame.
        for seq in (None, None, True, 7, 6):
            self.event(seq, "step/start")
        self.assertEqual(sum(row["model"] for row in activity), 9)

    def test_delayed_start_does_not_erase_confirmed_usage(self):
        self.event(2, "assistant/message", usage={"inputTokens": 6, "outputTokens": 2, "totalTokens": 8})
        self.event(1, "step/start")
        self.event(3, "turn/end", reason={"kind": "completed"})
        self.check(6, 2)
        self.assertEqual(self.client.last_usage["attempts"][0]["status"], "done")

    def test_separate_cache_totals_and_unique_remainders(self):
        self.event(1, "assistant/message", usage={"inputTokens": 10, "outputTokens": 3,
                                                  "cacheReadTokens": 4, "cacheWriteTokens": 2})
        first = self.events[-1][1]
        self.check(16, 3)
        self.assertEqual((first["uncached_input_tokens"], first["cache_read_tokens"], first["cache_write_tokens"]),
                         (10, 4, 2))
        self.assertEqual((first["cache_hit_pct"], first["non_hit_input_tokens"]), (25, 12))
        self.assertFalse(first["cache_read_inferred"] or first["cache_write_inferred"])
        self.event(2, "assistant/message", step=2,
                   usage={"inputTokens": 1, "cacheReadTokens": 0, "outputTokens": 3, "totalTokens": 4})
        self.check(17, 6)
        total = self.events[-1][1]
        self.assertEqual((total["uncached_input_tokens"], total["cache_read_tokens"], total["cache_write_tokens"]),
                         (11, 4, 2))
        self.assertTrue(total["cache_write_inferred"])
        self.assertEqual(total["cache_hit_pct"], 23.53)
        self.assertEqual(len(first["attempts"]), 1)
        self.assertEqual(total["attempts"][1]["cache_write_tokens"], 0)

    def test_mixed_omitted_cache_buckets_recover_before_aggregation(self):
        self.event(1, "assistant/message", usage={"inputTokens": 3, "outputTokens": 1,
                                                  "cacheWriteTokens": 197, "totalTokens": 201})
        self.event(2, "assistant/message", step=2, usage={"inputTokens": 2, "outputTokens": 6,
                                                          "cacheReadTokens": 180, "totalTokens": 198})
        self.event(3, "assistant/message", step=3, usage={"inputTokens": 8, "outputTokens": 3, "totalTokens": 11})
        row = self.events[-1][1]
        self.check(400, 10)
        self.assertEqual((row["cache_read_tokens"], row["cache_write_tokens"], row["uncached_input_tokens"]),
                         (180, 207, 13))
        self.assertEqual((row["cache_hit_pct"], row["non_hit_input_tokens"]), (45, 220))
        self.assertTrue(row["cache_read_inferred"] and row["cache_write_inferred"])
        self.assertEqual([(r["cache_read_tokens"], r["cache_write_tokens"]) for r in row["attempts"]],
                         [(0, 197), (180, 10), (0, 0)])
        self.assertEqual(row["attempts"][1]["cache_hit_pct"], 93.75)

    def test_usage_caches_retry_replay_and_multiple_steps(self):
        self.event(1, "step/start")
        self.check()
        stream = [
            {"type": "chunk", "chunk": {"type": "usage", "usage": {"inputTokens": 0, "outputTokens": 1, "totalTokens": 1}}},
            {"type": "chunk", "chunk": {"type": "usage", "usage": {"inputTokens": 3, "outputTokens": 1, "totalTokens": 6}}},
        ]
        self.event(2, "assistant/attempt", stream=stream)
        self.check(5, 1)
        self.event(3, "llm/retry-started")
        self.event(4, "assistant/message", stream=stream, usage={
            "inputTokens": 2, "cacheReadTokens": 2, "cacheWriteTokens": 3, "reasoningTokens": 1,
            "outputTokens": 2, "cost": 0, "raw": "private"})
        self.check(12, 3)
        self.event(3, "llm/retry-started")
        self.event(2, "assistant/attempt", stream=stream)
        self.event(13, "assistant/message", owner="foreign", usage={"inputTokens": 9, "outputTokens": 3})
        self.check(12, 3)
        self.event(5, "step/start", step=2)
        self.check()
        self.event(6, "assistant/message", step=2, stream=stream)
        self.check(17, 4)
        self.event(7, "assistant/message", step=2, stream=stream)
        self.event(8, "turn/end", reason={"kind": "completed"})
        self.check(17, 4)
        total = self.events[-1][1]
        self.assertIsNone(total["cache_read_tokens"])
        self.assertIsNone(total["cache_write_tokens"])
        self.assertIsNone(total["cache_hit_pct"])
        self.assertIsNone(total["non_hit_input_tokens"])
        self.assertEqual([(r["step"], r["retry"], r["status"], r["input_tokens"]) for r in total["attempts"]],
                         [(1, 0, "failed", 5), (1, 1, "done", 7), (2, 0, "done", 5)])
        self.assertNotIn("private", repr(self.events))

    def test_no_partial_total_when_any_attempt_lacks_usage(self):
        self.event(1, "assistant/attempt", stream=1)
        self.event(2, "llm/retry-started")
        self.event(3, "assistant/message", usage={"inputTokens": 4, "outputTokens": 5, "totalTokens": 9})
        self.event(4, "turn/end", reason={"kind": "completed"})
        self.check()
        self.assertEqual([r["input_tokens"] for r in self.events[-1][1]["attempts"]], [None, 4])

    def test_pending_attempt_clears_preceding_cache_subtotals(self):
        self.event(1, "assistant/message", usage={"inputTokens": 2, "cacheReadTokens": 4, "outputTokens": 1, "totalTokens": 7})
        self.event(2, "step/start", step=2)
        self.check()
        total = self.events[-1][1]
        self.assertIsNone(total["cache_read_tokens"])
        self.assertIsNone(total["cache_hit_pct"])
        self.assertEqual(total["attempts"][1]["status"], "unknown")

    def test_interrupted_message_is_not_success_but_reported_usage_counts(self):
        self.event(1, "assistant/message", interrupted=True,
                   usage={"inputTokens": 2, "cacheReadTokens": 6, "outputTokens": 1, "totalTokens": 9})
        self.check(8, 1)
        self.assertEqual(self.events[-1][1]["attempts"][0]["status"], "failed")

    def test_inconsistent_or_unsupported_counts_are_unknown(self):
        for seq, sample in enumerate([
                {}, "private", {"inputTokens": 2, "outputTokens": 2}, {"totalTokens": 3},
                {"inputTokens": True, "outputTokens": 2, "totalTokens": 3},
                {"inputTokens": 2, "outputTokens": 2, "reasoningTokens": 3, "totalTokens": 4},
                {"inputTokens": 2, "outputTokens": 2, "cacheReadTokens": 2, "totalTokens": 4},
                {"inputTokens": 2, "outputTokens": 2, "cacheReadTokens": 0, "cacheWriteTokens": 0, "totalTokens": 5},
                {"inputTokens": 2, "outputTokens": 2, "totalTokens": 2**53},
                {"inputTokens": 2, "outputTokens": -1, "totalTokens": 1}]):
            with self.subTest(sample=sample):
                self.event(seq, "assistant/message", usage=sample)
                self.check()
        self.event(100, "assistant/message", usage={"inputTokens": 0, "outputTokens": 0, "totalTokens": 0})
        self.check(0, 0)
        self.assertIsNone(self.events[-1][1]["cache_hit_pct"])
