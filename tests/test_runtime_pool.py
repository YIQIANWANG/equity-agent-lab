"""Offline multi-turn stdio protocol and lifecycle checks with no network or model."""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from equity_agent_lab.workbench.runtime import run
from equity_agent_lab.workbench.runtime_pool import RuntimePool

STUB = r'''
import json, os, sys, time
from pathlib import Path
home = Path.home()
pid = str(os.getpid())
patch = Path(sys.argv[-1])
print("EAL_POLICY_READY_V1", file=sys.stderr, flush=True)
sid = message = None
sequence = 0

def send(**kw):
    print(json.dumps({"jsonrpc": "2.0", **kw}), flush=True)

def event(kind, data):
    send(method="session.event", params=dict(sessionId=sid, event=dict(type=kind, data=data)))

for line in sys.stdin:
    req = json.loads(line)
    assert req["id"] == sequence + 1
    sequence += 1
    params, method, result = req["params"], req["method"], {}
    if method == "initialize":
        assert sequence == 1
        result["serverInfo"] = {"name":"deepseek-harness-sdk-runtime"}
    elif method == "session/resume":
        assert sequence == 2 and not sid
        sid = params["sessionId"]
        (home / (sid + "-restored")).write_text(pid)
    elif method == "session/prompt":
        assert patch.is_file()
        assert sid is None or params["sessionId"] == sid
        sid = params["sessionId"]
        message = params["contentBlocks"][0]["text"]
        with (home / "attempts").open("a") as f:
            print(pid, sid, message, file=f)
        (home / pid).write_text(str(patch))
        result["messageId"] = "test"
    elif method == "session/wait":
        assert params == {"sessionId": sid}
        if message == "orphan":
            import subprocess
            child = subprocess.Popen([sys.executable, "-B", "-c", "import time;time.sleep(30)"])
            (home / "child").write_text(str(child.pid))
            os._exit(0)
        if message == "break":
            sys.exit(1)
        if message == "hang":
            time.sleep(60)
        if message == "approve":
            send(method="approval/request", id="ask", params=dict(sessionId=sid, toolName="mcp__equity-lab__records"))
            assert json.loads(input())["result"]["outcome"] == "allowed-once"
        event("assistant/message", dict(turn=1, step=1, usage=dict(inputTokens=2,outputTokens=3,totalTokens=5),
            message=dict(content=[dict(type="text",text=pid)])))
        event("turn/end", dict(reason=dict(kind="completed")))
    elif method == "shutdown":
        send(id=sequence, result={})
        break
    else:
        sys.exit(2)
    send(id=sequence, result=result)
'''


class PooledRuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).absolute()
        stub = self.home / "dsh"
        stub.write_text("#!" + sys.executable + " -B\n" + STUB)
        stub.chmod(0o700)
        env = patch.dict(os.environ, {"EAL_DSH_ENABLED": "1", "EAL_DSH_HOME": str(self.home),
                         "EAL_DSH_PROVIDER": "test-provider", "EAL_DSH_MODEL": "test-model",
                         "EAL_DSH_BIN": str(stub), "TMPDIR": str(self.home)}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.pool = RuntimePool(limit=2)
        self.addAsyncCleanup(self.pool.close)

    async def ask(self, sid=None, message="normal", *, timeout=5, agent=None, approve=None):
        events = []
        await run(message, sid, lambda *e: events.append(e), approve, pool=self.pool, timeout=timeout,
                  agent_id=agent)
        sessions = [value for kind, value in events if kind == "session"]
        pid, = [value for kind, value in events if kind == "delta"]
        units = [(u["input_tokens"], u["output_tokens"]) for k, u in events if k == "usage"]
        self.assertEqual(units[-1], (2, 3))
        self.assertEqual(len(sessions), 1)
        return sessions[0], pid

    async def wait_until(self, callback):
        for _ in range(300):
            if callback():
                return
            await asyncio.sleep(.01)
        self.fail("未观察到预期的进程状态")

    def assert_reaped(self, pid):
        self.assertFalse(Path((self.home / pid).read_text()).exists())
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid), 0)

    async def test_same_session_reuses_only_its_host_and_resets_callbacks(self):
        (a, p1), (b, p2) = await asyncio.gather(self.ask(), self.ask())
        self.assertNotEqual(a, b)
        self.assertNotEqual(p1, p2)
        allowed = AsyncMock(return_value=True)
        self.assertEqual(await self.ask(a, "approve", approve=allowed), (a, p1))
        allowed.assert_awaited_once()
        self.assertEqual(await self.ask(b), (b, p2))
        self.assertFalse((self.home / (a + "-restored")).exists())
        await self.pool.close()
        for pid in (p1, p2):
            self.assert_reaped(pid)
        with self.assertRaises(RuntimeError):
            await self.ask(a)

    async def test_bound_evicts_oldest_idle_and_resumes_after_config_change(self):
        a, p1 = await self.ask()
        b, p2 = await self.ask()
        await self.ask(a)
        await self.ask()
        self.assert_reaped(p2)
        with patch.dict(os.environ, EAL_DSH_MODEL="other"):
            _, replacement = await self.ask(a)
        self.assert_reaped(p1)
        self.assertEqual((self.home / (a + "-restored")).read_text(), replacement)
        _, nextpid = await self.ask(b, agent="valuation")
        self.assertEqual((self.home / (b + "-restored")).read_text(), nextpid)
        profile = self.home / "profiles/sdk-preset"
        profile.mkdir(parents=True)
        (profile / "cordis.patch.yml").write_text("[]")
        _, changed = await self.ask(b, agent="valuation")
        self.assertNotEqual(nextpid, changed)
        self.assert_reaped(nextpid)

    async def test_changed_profile_during_first_prompt_is_not_reused(self):
        async def update(_):
            profile = self.home / "profiles/sdk-preset"
            profile.mkdir(parents=True)
            (profile / "cordis.patch.yml").write_text("[]")
            return True

        sid, pid = await self.ask(message="approve", approve=update)
        self.assertNotEqual((await self.ask(sid))[1], pid)
        self.assert_reaped(pid)

    async def test_idle_timeout_reaps_and_next_turn_recovers(self):
        self.pool.idle_seconds = .05
        sid, pid = await self.ask()
        await self.wait_until(lambda: not Path((self.home / pid).read_text()).exists())
        self.assert_reaped(pid)
        self.assertNotEqual(pid, (await self.ask(sid))[1])

    async def test_exited_host_with_live_mcp_holding_pipes_is_reaped(self):
        sid, pid = await self.ask()
        with self.assertRaises(RuntimeError):
            await asyncio.wait_for(self.ask(sid, "orphan", timeout=.5), 3)
        self.assert_reaped(pid)
        child = int((self.home / "child").read_text())

        def gone():
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                return True
            return False

        await self.wait_until(gone)
        self.assertNotEqual((await self.ask(sid))[1], pid)

    async def test_midturn_crash_is_never_replayed(self):
        sid, pid = await self.ask()
        with self.assertRaisesRegex(RuntimeError, "^DSH 会话运行失败$"):
            await self.ask(sid, "break")
        self.assert_reaped(pid)
        self.assertNotEqual((await self.ask(sid))[1], pid)
        self.assertEqual((self.home / "attempts").read_text().count("break"), 1)

    async def test_timeout_and_cancel_do_not_retire_sibling(self):
        a, p1 = await self.ask()
        b, p2 = await self.ask()
        with self.assertRaises(RuntimeError):
            await self.ask(a, "hang", timeout=.2)
        self.assert_reaped(p1)
        _, p3 = await self.ask(a)
        task = asyncio.create_task(self.ask(a, "hang"))
        await self.wait_until(lambda: (self.home / "attempts").read_text().count("hang") == 2)
        with self.assertRaises(RuntimeError):
            await self.ask(a)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assert_reaped(p3)
        self.assertEqual(await self.ask(b), (b, p2))

    async def test_bound_active_sessions_queue_and_close_cancels(self):
        a, p1 = await self.ask()
        b, p2 = await self.ask()
        tasks = [asyncio.create_task(self.ask(sid, "hang")) for sid in [a, b]]
        await self.wait_until(lambda: (self.home / "attempts").read_text().count("hang") == 2)
        with self.assertRaises(RuntimeError):
            await self.ask(timeout=.1)
        self.assertEqual(len((self.home / "attempts").read_text().splitlines()), 4)
        await self.pool.close()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        self.assertTrue(all(isinstance(r, asyncio.CancelledError) for r in results))
        self.assert_reaped(p1)
        self.assert_reaped(p2)
