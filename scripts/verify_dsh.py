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
from equity_agent_lab.workbench import preset, runtime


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
      model: {provider, id, name:id}, stream: request => fixture.stream(id, request),
    }),
    async *stream(id, request) {
      if (++calls > 2) throw new Error("Unexpected step");
      if (id === "probe" || id === "review") {
        const [user] = request.messages;
        const prompt = id === "review" ? "投研评审：合成论点\\n核对证据 E1。" : "不要调用工具。请仅回复 EAL_a1b2c3d4";
        if (calls !== 1 || request.messages.length !== 1 || user.role !== "user"
            || user.content.length !== 1 || user.content[0].type !== "text"
            || user.content[0].text !== prompt
            || request.tools?.length || request.system || request.toolHistory?.tools?.length
            || request.toolHistory?.updates?.length || process.cwd() === process.env.HOME) {
          throw new Error("Unexpected content in isolated turn");
        }
      }
      if (id === "research" && calls === 1) {
        for (const [index, [name, args]] of REQUESTS.entries()) {
          const callId = "verify-" + index, raw = JSON.stringify(args);
          yield {type:"block-start", index, blockType:"tool-call"};
          yield {type:"tool-call-delta", index, name, id:callId, argumentsDelta:raw};
          yield {type:"block-end", index, block:{type:"tool-call", name, id:callId, arguments:raw}};
        }
        yield {type:"usage", usage:{inputTokens:1, outputTokens:2, totalTokens:3}};
        yield {type:"usage", usage:{inputTokens:3, cacheReadTokens:5, outputTokens:4, totalTokens:12}};
        yield {type:"finish", reason:{kind:"tool-calls"}};
        return;
      }
      const text = id === "probe" ? "EAL_a1b2c3d4" : "离线固定回复。";
      yield {type:"block-start", index:0, blockType:"text"};
      yield {type:"text-delta", index:0, text:text.slice(0,2)};
      yield {type:"text-delta", index:0, text:text.slice(2)};
      yield {type:"block-end", index:0, block:{type:"text", text}};
      yield {type:"usage", usage:{inputTokens:7, outputTokens:8, totalTokens:15, reasoningTokens:2}};
      yield {type:"finish", reason:{kind:"stop"}};
    },
  };
  ctx.llm.registerAdapter(["eal-offline-fixture"], fixture);
}
"""


CASES = {
    "records": {}, "strategies": {}, "replay": {},
    "sample": {"strategy_id": "a" * 64, "mode": "single"},
    "stock_lookup": {"name": "贵州茅台"},
    "stock_research": {"symbol": "600519.SH", "scope": "overview"},
    "stock_backtest": {"symbol": "000001.SZ", "strategy_id": "b" * 64,
                       "start": "2025-01-06", "end": "2025-01-17"},
}

# Installed only inside the scratch checkout, at the same module path used
# by the normal MCP client. Never import the HTTP bridge or touch its server.
MCP = """
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    method, params = msg["method"], msg.get("params", {})
    if method == "initialize":
        result = dict(protocolVersion=params["protocolVersion"], capabilities={"tools": {}},
                      serverInfo={"name": "offline", "version": "1"})
    elif method == "tools/list":
        result = {"tools": [dict(name=name, description="offline", inputSchema={
            "type": "object", "properties": {k: {"type": "string"} for k in args},
            "required": list(args), "additionalProperties": False}) for name, args in CASES.items()]}
    elif method == "tools/call":
        name = params["name"]
        if params.get("arguments", {}) != CASES[name]:
            raise SystemExit(1)
        result = {"content": [{"type": "text", "text": "offline-ok:" + name}]}
    elif method == "ping":
        result = {}
    else:
        raise SystemExit(1)
    print(json.dumps(dict(jsonrpc="2.0", id=msg["id"], result=result)), flush=True)
"""


async def turn(resume=None, *, requests=(), probe=False, review=False):
    events, decisions, calls, results = [], [], {}, set()
    original = runtime._Client.event
    expected = {"verify-" + str(i): request for i, request in enumerate(requests)}

    def observe(client, params):
        event = params["event"]
        data = event["data"]
        if event["type"] == "tool/call":
            call = data["callId"]
            request = data["name"], json.loads(data["arguments"])
            if call in calls or request != expected.get(call):
                raise ValueError("出现意外的工具请求")
            calls[call] = request
        elif event["type"] == "tool/result":
            message = data["message"]
            call = message["toolCallId"]
            name, args = calls[call]
            if name == "skill":
                directory = ".dsh" if args["name"].startswith("investing-") else ".agents"
                file = runtime.ROOT / directory / "skills" / args["name"] / "SKILL.md"
                marker = file.read_text(encoding="utf-8").partition("\n---\n")[2].strip()
            else:
                marker = "offline-ok:" + name.split("__")[-1]
            if (marker and not message.get("isError") and not data.get("error")
                    and any(marker in block.get("text", "") for block in message["content"])):
                results.add(call)
        return original(client, params)

    async def reject(scope):
        decisions.append(scope)
        return False

    os.environ["EAL_DSH_MODEL"] = "probe" if probe else "research" if requests else "fixture"
    message = "不要调用工具。请仅回复 EAL_a1b2c3d4" if probe else "离线协议验证"
    if review:
        os.environ["EAL_DSH_MODEL"] = "review"
        message = "投研评审：合成论点\n核对证据 E1。"
    reply = ["EA", "L_a1b2c3d4"] if probe else ["离线", "固定回复。"]
    with patch.object(runtime._Client, "event", observe):
        await runtime.run(message, resume, lambda *event: events.append(event), reject, timeout=30,
                          probe=probe, review=review)
    sessions = [text for kind, text in events if kind == "session"]
    # Each turn has its own meter, including when the same session is resumed.
    usage = [item for kind, item in events if kind == "usage" and item["input_tokens"] is not None]
    expected_usage = [(8, 4), (15, 12)] if requests else [(7, 8)]
    if usage != [dict(input_tokens=i, output_tokens=o, cost_usd=None) for i, o in expected_usage]:
        raise RuntimeError("DSH 单轮用量不匹配")
    if (len(sessions) != 1 or not sessions[0] or resume and sessions[0] != resume
            or [text for kind, text in events if kind == "delta"] != reply
            or decisions or expected != calls or results != set(expected)):
        raise RuntimeError("DSH 会话、分块或只读工具调用不符合预期")
    return sessions[0]


async def check_gpt_reference(root, binary, env):
    """Use only fake refs, the sandboxed SDK and an empty disposable profile."""
    private = root / ".dsh"
    private.mkdir(mode=0o700)
    store = private / ".credentials.yaml"
    original = "version: 1\nrefs:\n  OPENAI_API_KEY: offline-example\n  OTHER_KEY: hidden-example\n"
    store.write_text(original)
    store.chmod(0o600)
    observer = root / "verify-reference.mjs"
    observer.write_text(r"""
export const inject = ["credentials"]
export async function apply(ctx) {
  const c = ctx.credentials
  const info = await c.describe("OPENAI_API_KEY")
  if (!info.configured || info.writable || info.masked ||
      (await c.resolve("OPENAI_API_KEY"))?.value !== "offline-example" ||
      await c.resolve("OTHER_KEY") || (await c.listRecords()).length) throw Error("scope")
  try { await c.set("OPENAI_API_KEY", "wrong") } catch {
    process.stderr.write("EAL_READ_ONLY_REF_OK\n")
    return
  }
  throw Error("unexpected write")
}
""", encoding="utf-8")
    gpt = dict(id="gpt-example", contextWindow=8192, maxTokens=500)
    # Both HOME and the generated credential path must point inside the test workspace.
    if Path.home() != root:
        raise RuntimeError("未隔离测试用户目录")
    rows = json.loads(preset.build_patch(root, gpt=gpt))
    rows.append({"insert": [{"id": "verify-reference", "name": observer.as_uri(),
                             "inject": ["credentials"]}]})
    overlay = root / "scope.yml"
    overlay.write_text(json.dumps(rows), encoding="utf-8")
    frames = [{"id": 1, "method": "initialize", "params": {"cwd": str(root),
               "provider": "openai", "model": gpt["id"], "approvalRequests": True}},
              {"id": 2, "method": "shutdown", "params": {}}]
    probe = subprocess.run([*SANDBOX, binary, "--profile", "sdk-preset", "--patch", str(overlay)],
                           env=env, text=True, timeout=30, capture_output=True,
                           input="".join(json.dumps(dict(r, jsonrpc="2.0")) + "\n" for r in frames))
    if probe.returncode or "EAL_READ_ONLY_REF_OK" not in probe.stderr or store.read_text() != original:
        raise RuntimeError("桌面 GPT 凭据隔离测试失败")


async def verify(root, binary):
    # No existing home, .env, personal profile or HTTP client is copied.
    for name in (".agents/skills", "integrations/dsh", ".venv"):
        link = root / name
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(ROOT / name, target_is_directory=True)
    bridge = root / "equity_agent_lab/workbench"
    bridge.mkdir(parents=True)
    (bridge.parent / "__init__.py").touch()
    (bridge / "__init__.py").touch()
    (bridge / "mcp.py").write_text(f"CASES = {CASES!r}\n" + MCP, encoding="utf-8")
    extensions = preset.linked_skills(ROOT)
    requests = [("skill", {"name": name}) for name in ("stock-analysis", "strategy-research", *extensions)]
    requests.extend(("mcp__equity-lab__" + key, args) for key, args in CASES.items())
    home = root / "empty-home"
    home.mkdir(mode=0o700)
    plugin = root / "fixture.mjs"
    plugin.write_text("const REQUESTS = " + json.dumps(requests) + ";\n" + ADAPTER, encoding="utf-8")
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
        await check_gpt_reference(root, binary, dict(env, DSH_HOME=str(home), DSH_PRIMARY_RUNTIME=""))
        session = await turn()
        await turn(session)
        for name in extensions:
            link = root / ".dsh/skills" / name
            link.parent.mkdir(exist_ok=True)
            link.symlink_to((ROOT / ".dsh/skills" / name).resolve(), target_is_directory=True)
        await turn(requests=requests)
        (root / "AGENTS.md").write_text("此内容不得进入连通测试或投研评审。", encoding="utf-8")
        await turn(probe=True)
        print("模型连通测试仅发送固定短句，未包含上下文、工具或 Skill。")
        first = await turn(review=True)
        second = await turn(review=True)
        if len({session, first, second}) != 3:
            raise RuntimeError("投研评审复用了其他会话")
        print("两次投研评审分别使用新会话，仅发送指定评审内容，未包含其他上下文、工具或 Skill。")
        print(f"已执行 {2 + len(extensions)} 项 Skill 和 {len(CASES)} 个只读 MCP 替身，无需审批。")


def main():
    binary = shutil.which("dsh", path=PATH)
    if (sys.platform != "darwin" or not os.access(SANDBOX[0], os.X_OK)
            or not binary or not os.access(ROOT / ".venv/bin/python", os.X_OK)):
        raise SystemExit("需要 macOS sandbox-exec、DSH CLI 和项目 .venv/bin/python")
    scratch = ROOT / "tmp"
    if scratch.is_symlink():
        raise SystemExit("项目 tmp 不能是软链接")
    scratch.mkdir(exist_ok=True)
    requested = Path(os.environ.get("TMPDIR", "")).resolve()
    if scratch in requested.parents and requested.is_dir():
        scratch = requested
    previous = Path.cwd()
    with tempfile.TemporaryDirectory(dir=scratch, prefix="verify-dsh-") as name:
        try:
            os.chdir(name)
            asyncio.run(verify(Path(name), binary))
        except Exception:
            raise SystemExit("离线 DSH 验证未通过，请核对沙箱和 DSH SDK 版本") from None
        finally:
            os.chdir(previous)
    print("通过。已禁用全部网络，验证 GPT 凭据隔离、DSH 分块回复、用量累计和跨进程续聊。")


if __name__ == "__main__":
    main()
