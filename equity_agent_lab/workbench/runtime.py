"""One opt-in DSH sdk-preset stdio process per workbench turn."""
import asyncio
import json
import os
import re
import signal
from tempfile import TemporaryDirectory
from contextlib import suppress
from pathlib import Path
from typing import Optional
from uuid import uuid4


_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}")
# Never infer a safe action from an approval reason, suffix or different server.
ROOT = Path(__file__).resolve().parents[2]
_READ_ONLY = {
    "mcp__equity-lab__records": "查看本地研究记录列表（只读）",
    "mcp__equity-lab__strategies": "查看本地策略版本列表与规则（只读）",
    "mcp__equity-lab__sample": "预览策略的合成样本历史验证（不联网、不保存）",
    "mcp__equity-lab__replay": "复算离线合成历史样本（不联网、不保存）",
}


def _launch(gpt=None):
    if not gpt and os.environ.get("EAL_DSH_ENABLED") != "1":
        raise RuntimeError("未开启工作台 DSH 运行时")
    if os.environ.get("EAL_DSH_PATCH"):
        raise RuntimeError("请清除自定义补丁，使用项目研究预设")
    if gpt:
        home = Path.home() / ".equity-lab-dsh"
        home.mkdir(mode=0o700, exist_ok=True)
        provider, model = "openai", gpt["id"]
    else:
        home = Path(os.environ.get("EAL_DSH_HOME", ""))
        provider = os.environ.get("EAL_DSH_PROVIDER", "").strip()
        model = os.environ.get("EAL_DSH_MODEL", "").strip()
    if not (home.is_absolute() and home.is_dir() and provider and model):
        raise RuntimeError("需指定专用 DSH 目录、提供方和模型")
    args = [os.environ.get("EAL_DSH_BIN", "dsh"), "--profile", "sdk-preset"]
    reserved = {Path.home(), Path.home() / ".dsh", ROOT, ROOT / ".dsh"}
    if home.is_symlink() or home.resolve() in {p.resolve() for p in reserved}:
        raise RuntimeError("请指定独立 DSH 目录")
    # Credentials belong to the dedicated DSH installation. Never inherit the
    # workbench's environment wholesale (API keys, browser token, etc.).
    env = {k: os.environ[k] for k in ("PATH", "TMPDIR", "LANG", "TZ") if k in os.environ}
    env.update(HOME=str(home), DSH_HOME=str(home), DSH_PRIMARY_RUNTIME="")
    params = dict(cwd=str(ROOT), approvalRequests=True, provider=provider, model=model)
    return args, env, params


async def _monitor(reader, ready):
    # Drain diagnostics without relaying sensitive configuration or tool arguments.
    while True:
        line = await reader.readline()
        if not line:
            return
        if b"EAL_POLICY_READY_V1" in line:
            ready.set()


class _Client:
    def __init__(self, process, session, emit, approve):
        self.process, self.session = process, session
        self.emit, self.approve = emit, approve
        self.sequence = 0
        self.completed = False

    async def send(self, **frame):
        line = json.dumps(dict(jsonrpc="2.0", **frame)).encode() + b"\n"
        self.process.stdin.write(line)
        await self.process.stdin.drain()

    async def answer(self, request, active):
        identity, method = request["id"], request["method"]
        if type(identity) not in (int, str):
            raise ValueError
        if method != "approval/request":
            await self.send(id=identity, error={"code": -32601, "message": "Method not found"})
            return
        params = request["params"]
        scope = _READ_ONLY.get(params.get("toolName"))
        allowed = (active and params.get("sessionId") == self.session
                   and scope is not None and await self.approve(scope) is True)
        await self.send(id=identity, result={"outcome": "allowed-once" if allowed else "rejected"})

    def event(self, params):
        if params.get("sessionId") != self.session:
            return
        event = params["event"]
        kind, data = event["type"], event["data"]
        if kind == "tool/call":
            # Preserve the boundary between answers even for a redacted tool.
            self.emit("tool", data["name"] if data["name"] in _READ_ONLY else "其他工具")
        elif kind == "assistant/message":
            # DSH publishes completed steps. Replay only visible text and only
            # if the packed chunk boundaries reconstruct the public message.
            text = "".join(x["text"] for x in data["message"]["content"] if x["type"] == "text")
            chunks = [s for x in data.get("stream", []) if x["type"] == "text-chunks"
                      for s in x["texts"]]
            for part in chunks if "".join(chunks) == text else [text]:
                if part:
                    self.emit("delta", part)
        elif kind == "turn/end":
            if data["reason"]["kind"] != "completed":
                raise ValueError
            self.completed = True

    async def call(self, method, **params):
        self.sequence += 1
        await self.send(id=self.sequence, method=method, params=params)
        active = method in ("session/prompt", "session/wait")
        while True:
            frame = json.loads(await self.process.stdout.readline())
            if frame.get("jsonrpc") != "2.0":
                raise ValueError
            if "method" in frame:
                if "id" in frame:
                    await self.answer(frame, active)
                elif active and frame["method"] == "session.event":
                    self.event(frame["params"])
                continue
            if (type(frame.get("id")) is not int or frame["id"] != self.sequence
                    or "error" in frame or not isinstance(frame.get("result"), dict)):
                raise ValueError
            return frame["result"]

    async def turn(self, params, prompt, resume, ready):
        hello = await self.call("initialize", **params)
        if hello["serverInfo"]["name"] != "deepseek-harness-sdk-runtime":
            raise ValueError
        # DSH may still initialize if a non-critical plugin failed to load.
        await asyncio.wait_for(ready.wait(), 5)
        if resume is not None:
            await self.call("session/resume", sessionId=self.session)
        receipt = await self.call("session/prompt", sessionId=self.session,
                                  contentBlocks=[{"type": "text", "text": prompt}])
        if not isinstance(receipt["messageId"], str) or not receipt["messageId"]:
            raise ValueError
        self.emit("session", self.session)
        await self.call("session/wait", sessionId=self.session)
        if not self.completed:
            raise ValueError
        await self.call("shutdown")
        self.process.stdin.close()
        if await self.process.wait() != 0:
            raise ValueError


async def run(prompt: str, resume: Optional[str], emit, approve, *, timeout=900, gpt=None) -> None:
    """Run a single user prompt, keeping DSH session history in its own home."""
    if not prompt.strip() or (resume is not None and not _NAME.fullmatch(resume)):
        raise ValueError("无效的 DSH 输入或会话编号")
    from .preset import build_patch
    args, env, params = _launch(gpt) if gpt else _launch()
    root = ROOT / "tmp"
    if root.is_symlink():
        raise ValueError("临时目录不能是软链接")
    root.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(dir=root, prefix="dsh-") as temp:
        patch = Path(temp) / "research.patch.yml"
        patch.write_text(build_patch(ROOT, gpt=gpt), encoding="utf-8")
        env["TMPDIR"] = temp
        await _execute(args + ["--patch", str(patch)], env, params, prompt, resume, emit, approve, timeout)


async def _execute(args, env, params, prompt, resume, emit, approve, timeout):
    try:
        process = await asyncio.create_subprocess_exec(
            *args, env=env, start_new_session=True, limit=8 * 1024 * 1024,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE)
        ready = asyncio.Event()
        monitor = asyncio.create_task(_monitor(process.stderr, ready))
        try:
            client = _Client(process, resume or "session-" + uuid4().hex, emit, approve)
            await asyncio.wait_for(client.turn(params, prompt, resume, ready), timeout)
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                await process.communicate()
    except Exception:
        # Do not expose transport frames, tool payloads, provider errors or paths.
        raise RuntimeError("DSH 会话运行失败") from None
