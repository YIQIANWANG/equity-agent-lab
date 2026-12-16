"""Optional macOS integration check. Run from the checkout with python3 -B scripts/verify_dsh.py."""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from equity_agent_lab.workbench import runtime


SANDBOX = ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)(deny network*)"]
PATH = "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
PROBE = """
import socket
try:
    socket.socket().bind(("127.0.0.1", 0))
except PermissionError:
    raise SystemExit(0)
raise SystemExit(1)
"""

# The adapter emits predetermined protocol chunks. No transport, model or API key.
ADAPTER = """
export const inject = ["llm"];
export function apply(ctx) {
  let calls = 0;
  const fixture = {
    providerInfo: id => ({id, name:id}),
    providerRetryPolicy: () => undefined,
    imageRequestPricing: () => undefined,
    listModels: async () => [{id:"fixture", name:"fixture"}],
    resolveModel: async (provider, id) => ({provider, id, name:id}),
    prepareCall: async (provider, id) => ({
      model: {provider, id, name:id}, stream: () => fixture.stream(id),
    }),
    async *stream(id) {
      if (++calls > 2) throw new Error("Unexpected step");
      if (id === "approval" && calls === 1) {
        const name = "mcp__equity-lab__records", callId = "test-records";
        yield {type:"block-start", index:0, blockType:"tool-call"};
        yield {type:"tool-call-delta", index:0, name, id:callId, argumentsDelta:"{}"};
        yield {type:"block-end", index:0, block:{type:"tool-call", name, id:callId, arguments:"{}"}};
        yield {type:"finish", reason:{kind:"tool-calls"}};
        return;
      }
      const text = "离线固定回复。";
      yield {type:"block-start", index:0, blockType:"text"};
      yield {type:"text-delta", index:0, text:text.slice(0,2)};
      yield {type:"text-delta", index:0, text:text.slice(2)};
      yield {type:"block-end", index:0, block:{type:"text", text}};
      yield {type:"finish", reason:{kind:"stop"}};
    },
  };
  ctx.llm.registerAdapter(["eal-offline-fixture"], fixture);
}
"""


async def turn(resume=None, *, approval=False):
    events, decisions = [], []

    async def reject(scope):
        decisions.append(scope)
        return False

    os.environ["EAL_DSH_MODEL"] = "approval" if approval else "fixture"
    await runtime.run("离线协议验证", resume, lambda *event: events.append(event), reject, timeout=30)
    sessions = [text for kind, text in events if kind == "session"]
    expected = [("tool", "mcp__equity-lab__records")] if approval else []
    expected.extend([("delta", "离线"), ("delta", "固定回复。")])
    if (len(sessions) != 1 or not sessions[0] or resume and sessions[0] != resume
            or events != [("session", sessions[0]), *expected]
            or decisions != (["查看本地研究记录列表（只读）"] if approval else [])):
        raise RuntimeError("DSH 会话、分块或审批结果不符合预期")
    return sessions[0]


async def verify(root, binary):
    # Only the four project resources used by the real launcher are visible
    # through the test checkout. No existing home, .env or profile is copied.
    for name in (".agents/skills", "integrations/dsh", ".venv", "equity_agent_lab"):
        link = root / name
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(ROOT / name, target_is_directory=True)
    home = root / "empty-home"
    home.mkdir(mode=0o700)
    plugin = root / "fixture.mjs"
    plugin.write_text(ADAPTER, encoding="utf-8")
    rows = [{"id": key, "disabled": True} for key in (
        "llm-deepseek", "llm-deepseek-account", "llm-pi-ai", "web-search-deepseek",
        "web-deepseek-api", "web-fetch-http", "session-title-llm")]
    rows.append({"insert": [{"id": "local-only-fixture", "name": plugin.as_uri(), "inject": ["llm"]}]})
    overlay = root / "fixture.yml"
    overlay.write_text(json.dumps(rows), encoding="utf-8")
    launch = runtime._launch

    def offline():
        args, env, params = launch()
        return [*SANDBOX, *args, "--patch", str(overlay)], env, params

    env = dict(PATH=PATH, HOME=str(root), TMPDIR=str(root), EAL_DSH_HOME=str(home), EAL_DSH_ENABLED="1",
               EAL_DSH_BIN=binary, EAL_DSH_PROVIDER="eal-offline-fixture")
    with patch.dict(os.environ, env, clear=True), patch.object(runtime, "ROOT", root), \
            patch.object(runtime, "_launch", offline):
        probe = subprocess.run([*SANDBOX, sys.executable, "-I", "-B", "-S", "-c", PROBE],
                               capture_output=True, timeout=10)
        if probe.returncode:
            raise RuntimeError("无法确认网络已禁用，停止验证")
        session = await turn()
        await turn(session)
        await turn(approval=True)


def main():
    binary = shutil.which("dsh", path=PATH)
    if (sys.platform != "darwin" or not os.access(SANDBOX[0], os.X_OK)
            or not binary or not os.access(ROOT / ".venv/bin/python", os.X_OK)):
        raise SystemExit("需要 macOS sandbox-exec、DSH CLI 和项目 .venv/bin/python")
    scratch = ROOT / "tmp"
    if scratch.is_symlink():
        raise SystemExit("项目 tmp 不能是软链接")
    scratch.mkdir(exist_ok=True)
    previous = Path.cwd()
    with tempfile.TemporaryDirectory(dir=scratch, prefix="verify-dsh-") as name:
        try:
            os.chdir(name)
            asyncio.run(verify(Path(name), binary))
        except Exception:
            raise SystemExit("离线 DSH 验证未通过，请核对沙箱和 DSH SDK 版本") from None
        finally:
            os.chdir(previous)
    print("通过。已禁用全部网络，验证 DSH 分块回复、跨进程续聊和 MCP 审批拒绝。")


if __name__ == "__main__":
    main()
