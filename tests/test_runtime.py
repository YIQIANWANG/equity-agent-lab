"""Offline DSH protocol tests. No model, real CLI, credentials or host home."""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from equity_agent_lab.workbench.runtime import run


STUB = r'''
import json, os, sys, time
from pathlib import Path

home = Path(os.environ["DSH_HOME"])
assert home == Path.home() == Path(__file__).parent
assert "SECRET_TOKEN" not in os.environ
assert sys.argv[1:4] == ["--profile", "sdk-preset", "--patch"]
assert "equity-lab" in Path(sys.argv[4]).read_text()
mode = (home / "mode").read_text()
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
                             ("mcp__equity-lab__replay", sid, "rejected"),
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
        env = patch.dict(os.environ, dict(EAL_DSH_ENABLED="1", EAL_DSH_HOME=str(self.home),
                         EAL_DSH_PROVIDER="test-provider", EAL_DSH_MODEL="test-model",
                         EAL_DSH_BIN=str(stub),
                         SECRET_TOKEN="private-key", TMPDIR=str(self.home)), clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.events = []
        self.approve = AsyncMock(side_effect=lambda scope: scope.startswith("查看本地"))

    async def invoke(self, mode, timeout=5):
        (self.home / "mode").write_text(mode)
        resume = "existing-session" if mode in ("resume", "missing") else None
        await run("/permission test", resume, lambda *args: self.events.append(args),
                  self.approve, timeout=timeout)

    async def test_requires_explicit_enable_and_backend_configuration(self):
        with patch("asyncio.create_subprocess_exec") as launch:
            with patch.object(Path, "home", return_value=self.home):
                (self.home / ".dsh").mkdir()
                with patch.dict(os.environ, EAL_DSH_HOME=str(self.home / ".dsh")):
                    with self.assertRaises(RuntimeError):
                        await self.invoke("new")
            for key in ("ENABLED", "PROVIDER", "MODEL", "HOME", "PATCH"):
                with self.subTest(key=key), patch.dict(os.environ, {"EAL_DSH_" + key: "relative"
                                    if key in ("PATCH", "HOME") else ""}):
                    with self.assertRaises(RuntimeError):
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
            self.assertEqual(self.events[1:], [("tool", "mcp__equity-lab__records"),
                                               ("tool", "其他工具"), ("delta", "甲"),
                                               ("delta", "乙"), ("delta", "丙")])
            self.assertEqual([args.args for args in self.approve.await_args_list],
                             [("查看本地研究记录列表（只读）",),
                              ("复算离线合成历史样本（不联网、不保存）",)])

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
            await self.invoke("no-policy", timeout=1)
        self.assertEqual(self.events, [])
        self.assert_reaped()

    async def test_timeout_reaps_process(self):
        with self.assertRaises(RuntimeError):
            await self.invoke("hang", timeout=1)
        self.assert_reaped()
