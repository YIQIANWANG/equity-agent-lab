"""Optional macOS integration check. Run with .venv/bin/python -B scripts/verify_dsh.py."""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from equity_agent_lab.workbench import agents, preset, runtime
from equity_agent_lab.workbench.runtime_pool import RuntimePool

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
      const limit = id.startsWith("dispatch") ? 6 : id === "timing" ? 4 : 2;
      if (++calls > limit) throw new Error("Unexpected step");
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
      if (Object.hasOwn(ROLES, id)) {
        const names = request.tools.map(t => t.name).sort();
        if (JSON.stringify(names) !== JSON.stringify(ROLES[id].tools)
            || !request.messages.some(m => m.role === "system" && JSON.stringify(m).includes(ROLES[id].prompt))) {
          throw new Error("Unexpected role persona or tools");
        }
      }
      if ((id === "research" && calls === 1) || (id === "timing" && calls % 2)) {
        const list = id === "timing" ? [["mcp__equity-lab__records", {}]] : REQUESTS;
        for (const [index, [name, args]] of list.entries()) {
          const callId = "verify-" + calls + "-" + index, raw = JSON.stringify(args);
          yield {type:"block-start", index, blockType:"tool-call"};
          yield {type:"tool-call-delta", index, name, id:callId, argumentsDelta:raw};
          yield {type:"block-end", index, block:{type:"tool-call", name, id:callId, arguments:raw}};
        }
        yield {type:"usage", usage:{inputTokens:1, outputTokens:2, totalTokens:3}};
        yield {type:"usage", usage:{inputTokens:3, cacheReadTokens:5, outputTokens:4, totalTokens:12}};
        yield {type:"finish", reason:{kind:"tool-calls"}};
        return;
      }
      const text = id.startsWith("dispatch") ? dispatch(id, request) : id === "probe" ? "EAL_a1b2c3d4" : "离线固定回复。";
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


# Observe the actual SDK adapter input, not the workbench's pre-rendered prompt.
# Only counts and fixture markers leave the adapter. Never log model payloads.
DISPATCH = r"""
import {appendFileSync, readFileSync} from "node:fs";
function dispatch(model, request) {
  const {turn, question} = JSON.parse(readFileSync(new URL("./turn.json", import.meta.url)));
  const tools = (request.tools || []).map(t => t.name).sort();
  const system = request.messages.filter(m => m.role === "system").map(m => m.content);
  const history = request.messages.filter(m => m.role !== "system").map(m => [m.role, m.content]);
  // DSH can append a separate user-role reminder on a new host.
  const users = request.messages.filter(m => m.role === "user").flatMap(m => m.content);
  const planner = !tools.length;
  const user = users.findLast(m => m.text?.startsWith(planner ? "投研评审：研究对话任务分派" : question));
  const role = planner ? "planner" : Object.keys(ROLES).find(k => JSON.stringify(system).includes(ROLES[k].prompt));
  if (!user || (planner ? request.system || request.messages.length !== 1 || request.toolHistory?.tools?.length
                        : !role || JSON.stringify(tools) !== JSON.stringify(ROLES[role].tools))) {
    throw Error("Unexpected dispatch role or tools");
  }
  const content = JSON.stringify(history);
  const input = JSON.stringify([request.system, system, history, request.tools]);
  const row = {role, model, pid:process.pid, chars:[...input].length,
               anchors:content.split("青竹4835").length - 1, firstAnswer:content.includes("答复1"),
               third:content.split("答复3").length - 1, sixth:content.includes("答复6"),
               combined:user.text.includes("财务结论甲") && user.text.includes("估值结论乙")};
  appendFileSync(new URL("./calls.ndjson", import.meta.url), JSON.stringify(row) + "\n");
  if (planner) return JSON.stringify({agents:["financial-analysis", "valuation"]});
  if (turn === 6 && role === "financial-analysis") return "财务结论甲";
  if (turn === 6 && role === "valuation") return "估值结论乙";
  return "答复" + turn;
}
"""


CASES = {
    "records": {}, "strategies": {},
    "stock_lookup": {"name": "贵州茅台"},
    "stock_research": {"symbol": "600519.SH", "scope": "overview"},
    "stock_backtest": {"symbol": "000001.SZ", "strategy_id": "b" * 64,
                       "start": "2025-01-06", "end": "2025-01-17"},
}

# Installed only inside the scratch checkout, at the same module path used
# by the normal MCP client. Never import the HTTP bridge or touch its server.
MCP = """
import json, os, sys
from pathlib import Path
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
        with (Path.cwd() / "mcp-pids").open("a") as pids:
            print(os.getpid(), file=pids)
        if params.get("arguments", {}) != CASES[name]:
            raise SystemExit(1)
        result = {"content": [{"type": "text", "text": "offline-ok:" + name}]}
    elif method == "ping":
        result = {}
    else:
        raise SystemExit(1)
    print(json.dumps(dict(jsonrpc="2.0", id=msg["id"], result=result)), flush=True)
"""


async def turn(resume=None, *, requests=(), probe=False, review=False, agent_id=None, pool=None, timings=None):
    events, decisions, calls, results = [], [], {}, set()
    original = runtime._Client.event
    step = 3 if pool is not None and resume else 1
    expected = {f"verify-{step}-{i}": request for i, request in enumerate(requests)}
    started, pid = time.monotonic(), None

    def emit(kind, value):
        if timings is not None and kind == "delta" and not any(k == "delta" for k, _ in events):
            timings.append((pid, round((time.monotonic() - started) * 1000)))
        events.append((kind, value))

    def observe(client, params):
        nonlocal pid
        pid = client.process.pid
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
                file = runtime.ROOT / ".agents/skills" / args["name"] / "SKILL.md"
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
    if timings is not None:
        os.environ["EAL_DSH_MODEL"] = "timing"
    if agent_id:
        os.environ["EAL_DSH_MODEL"] = agent_id
    if review:
        os.environ["EAL_DSH_MODEL"] = "review"
        message = "投研评审：合成论点\n核对证据 E1。"
    reply = ["EA", "L_a1b2c3d4"] if probe else ["离线", "固定回复。"]
    with patch.object(runtime._Client, "event", observe):
        await runtime.run(message, resume, emit, reject, timeout=30,
                          probe=probe, review=review, agent_id=agent_id, pool=pool)
    sessions = [text for kind, text in events if kind == "session"]
    # Each turn has its own meter, including when the same session is resumed.
    usage = [item for kind, item in events if kind == "usage" and item["input_tokens"] is not None]
    expected_usage = [(8, 4), (15, 12)] if requests else [(7, 8)]
    if [(u["input_tokens"], u["output_tokens"], u["cost_usd"]) for u in usage] != [
            (i, o, None) for i, o in expected_usage]:
        raise RuntimeError("DSH 单轮用量不匹配")
    if (len(sessions) != 1 or not sessions[0] or resume and sessions[0] != resume
            or [text for kind, text in events if kind == "delta"] != reply
            or decisions or expected != calls or results != set(expected)):
        raise RuntimeError("DSH 会话、分块或只读工具调用不符合预期")
    return sessions[0]


async def compare_hosts(root):
    """Each of the four timed turns calls a real stdio MCP fixture exactly once."""
    pids = root / "mcp-pids"
    for title, expected, pool in (("逐轮启动", 2, None), ("常驻复用", 1, RuntimePool())):
        pids.write_text("")
        times = []
        try:
            sid = None
            for _ in range(2):
                sid = await turn(sid, requests=[("mcp__equity-lab__records", {})], pool=pool, timings=times)
            mcp = pids.read_text().splitlines()
            if (len(mcp) != 2 or len(times) != 2 or len(set(mcp)) != expected
                    or len({pid for pid, _ in times}) != expected):
                raise RuntimeError("DSH 或 MCP 进程复用不符合预期")
            print(f"{title}，首段可见文本耗时 {times[0][1]}/{times[1][1]} ms，"
                  f"DSH 与 MCP 各启动 {expected} 个进程。")
        finally:
            if pool:
                await pool.close()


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
    gpt = {"id": "gpt-example", "contextWindow": 8192, "maxTokens": 500}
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
    probe = await asyncio.to_thread(
        subprocess.run, [*SANDBOX, binary, "--profile", "sdk-preset", "--patch", str(overlay)],
        env=env, text=True, timeout=30, capture_output=True, check=False,
        input="".join(json.dumps(dict(r, jsonrpc="2.0")) + "\n" for r in frames),
    )
    if probe.returncode or "EAL_READ_ONLY_REF_OK" not in probe.stderr or store.read_text() != original:
        raise RuntimeError("桌面 GPT 凭据隔离测试失败")


async def check_dispatch(root):
    """Check continuity and metering through Chat, including a two-specialist handoff."""
    from equity_agent_lab.workbench.chat import Chat
    from equity_agent_lab.workbench.models import Catalog, FileModel
    from equity_agent_lab.workbench.store import Store

    os.environ["EAL_DSH_MODEL"] = "dispatch"
    store = Store(root)
    chat = Chat(store, None, Catalog(store, local=True))
    main = agents.DEFAULT_AGENT
    # Three distinct models: global default, session override and finance override.
    for name in ("dispatch-session", "dispatch-finance"):
        chat.catalog._register(FileModel(provider="eal-offline-fixture", model=name), "file")
    ids = {r.model: r.id for r in chat.catalog.routes.values()}
    chat.catalog.defaults["financial-analysis"] = ids["dispatch-finance"]
    questions = (
        ("请记住本轮研究代号为青竹4835。整理一份研究提纲。", None),
        ("整理已有材料，再列出两项待核问题。", None),
        ("请核对它的财务状况与现金流。", "financial-analysis"),
        ("请判断它当前估值是否合理。", "valuation"),
        ("根据前文，复述最初的研究代号。", None),
        ("请同时核对财务表现和估值假设，综合给出结论。", None),
        ("根据刚才的结论继续检查现金流。", "financial-analysis"),
    )
    log = root / "calls.ndjson"
    direct, main_sessions = [], set()
    try:
        sid = chat.create("离线多轮验证", auto_dispatch=True, model_id=ids["dispatch-session"])["id"]
        chat.catalog.defaults["financial-analysis"] = None
        totals = [0, 0, 0]
        stream = chat.session(sid)
        for index, (question, preferred) in enumerate(questions, 1):
            log.write_text("")
            (root / "turn.json").write_text(json.dumps({"turn": index, "question": question}))
            offset = len(stream.events)
            chat.send(sid, str(index), question, preferred=preferred)
            await asyncio.wait_for(stream.task, 60)
            events = stream.events[offset:]
            rows = [json.loads(line) for line in log.read_text().splitlines()]
            usage = events[-1].get("usage", {})
            answer = "".join(e["text"] for e in events if e["type"] == "delta")
            # Fixture token values test accounting only, never estimate savings from them.
            if (events[-1]["type"] != "done" or answer != f"答复{index}"
                    or usage.get("input_tokens") != 7 * len(rows) or usage.get("output_tokens") != 8 * len(rows)
                    or len(usage.get("attempts", [])) != len(rows) or len(store.all("usage")) != index):
                raise RuntimeError(f"第 {index} 轮回复或计量异常")
            routes = [(r["role"], r["model"]) for r in rows]
            expected = [(r["role"], "dispatch-finance" if r["role"] == "financial-analysis"
                         else "dispatch-session") for r in rows]
            billed = [("planner" if p["phase"] == "plan" else p["agent_id"], p["model"])
                      for p in usage.get("breakdown", [])]
            if routes != expected or routes != billed:
                raise RuntimeError(f"第 {index} 轮实际型号与会话绑定或账单不符")
            totals[0] += len(rows)
            totals[1] += usage["input_tokens"]
            totals[2] += usage["output_tokens"]
            chat.send(sid, str(index), question, preferred=preferred)
            if stream.active or len(stream.events) != offset + len(events):
                raise RuntimeError("重复提交触发了额外执行")
            if not preferred:
                main_sessions.add(store.get("sessions", sid)["resume"])
            if index < 6:
                if (len(rows) != 1 or rows[0]["role"] != (preferred or main)
                        or rows[0]["anchors"] != 1 or rows[0]["firstAnswer"] != (index > 1)):
                    raise RuntimeError(f"第 {index} 轮路由或上下文异常")
                direct.extend(rows)
            elif index == 7:
                if (len(rows) != 1 or rows[0]["role"] != preferred or rows[0]["third"] != 1
                        or rows[0]["anchors"] != 1 or not rows[0]["sixth"]):
                    raise RuntimeError("协作后未恢复原专家上下文或重复注入历史")
            elif ([r["role"] for r in rows] != ["planner", "financial-analysis", "valuation", main]
                  or any(r["anchors"] != 1 or not r["firstAnswer"] for r in rows[1:])
                  or not rows[-1]["combined"]):
                raise RuntimeError("协作上下文或双专家汇总异常")
        if direct[0]["pid"] != direct[1]["pid"] or len(main_sessions) != 1:
            raise RuntimeError("同角色续聊未复用宿主或切换后未恢复主助手会话")
        print(f"五轮续聊共 {len(direct)} 次模型调用，消息与工具定义按 JSON 统计共 {sum(r['chars'] for r in direct)} 字符"
              "（不代表计费 Token）。")
        print(f"共七轮，含双专家协作及切回。{totals[0]} 次调用，离线固定计量输入 {totals[1]}、输出 {totals[2]}。")
    finally:
        await chat.close()


async def verify(root, binary):
    # No existing home, .env, personal profile or HTTP client is copied.
    shutil.copytree(preset.validate_skills(ROOT), root / ".agents/skills")
    shutil.copytree(ROOT / "agents", root / "agents")
    for name in ("integrations/dsh", ".venv"):
        link = root / name
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(ROOT / name, target_is_directory=True)
    bridge = root / "equity_agent_lab/workbench"
    bridge.mkdir(parents=True)
    (bridge.parent / "__init__.py").touch()
    (bridge / "__init__.py").touch()
    (bridge / "mcp.py").write_text(f"CASES = {CASES!r}\n" + MCP, encoding="utf-8")
    requests = [("skill", {"name": name}) for name in preset.SKILLS]
    requests.extend(("mcp__equity-lab__" + key, args) for key, args in CASES.items())
    home = root / ".equity-lab-dsh"
    home.mkdir(mode=0o700)
    plugin = root / "fixture.mjs"
    roles = {name: {"tools": sorted(["skill"] + ["mcp__equity-lab__" + t for t in role["tools"]]),
                    "prompt": "当前角色为" + role["label"]}
             for name, role in agents.catalog(root).items()}
    plugin.write_text("const REQUESTS = " + json.dumps(requests) + ";\nconst ROLES = "
                      + json.dumps(roles) + ";\n" + ADAPTER + DISPATCH, encoding="utf-8")
    rows = [{"id": key, "disabled": True} for key in (
        "llm-deepseek", "llm-deepseek-account", "llm-pi-ai", "web-search-deepseek",
        "web-deepseek-api", "web-fetch-http", "session-title-llm")]
    rows.append({"insert": [{"id": "local-only-fixture", "name": plugin.as_uri(), "inject": ["llm"]}]})
    overlay = root / "fixture.yml"
    overlay.write_text(json.dumps(rows), encoding="utf-8")
    launch = runtime._launch

    def offline(gpt=None, route=None):
        args, env, params = launch(gpt, route)
        return [*SANDBOX, *args, "--patch", str(overlay)], env, params

    env = {"PATH": PATH, "HOME": str(root), "TMPDIR": str(root), "EAL_DSH_HOME": str(home), "EAL_DSH_ENABLED": "1",
           "EAL_DSH_BIN": binary, "EAL_DSH_PROVIDER": "eal-offline-fixture"}
    with patch.dict(os.environ, env, clear=True), patch.object(runtime, "ROOT", root), \
            patch.object(runtime, "_launch", offline):
        probe = await asyncio.to_thread(
            subprocess.run, [*SANDBOX, sys.executable, "-I", "-B", "-S", "-c", PROBE],
            capture_output=True, timeout=10, check=False,
        )
        if probe.returncode:
            raise RuntimeError("无法确认网络已禁用，停止验证")
        await check_dispatch(root)
        await check_gpt_reference(root, binary, dict(env, DSH_HOME=str(home), DSH_PRIMARY_RUNTIME=""))
        from equity_agent_lab.workbench import dsh_home
        session = await turn()
        dsh_home.migrate(root, "copy")
        dsh_home.migrate(root, "verify")
        os.environ["EAL_DSH_HOME"] = str(dsh_home.project_home(root))
        dsh_home.migrate(root, "retire")
        await turn(session)
        await compare_hosts(root)
        await turn(requests=requests)
        for agent_id in roles:
            sid = await turn(agent_id=agent_id)
            if agent_id == "valuation":
                await turn(sid, agent_id=agent_id)
        print(f"已核对 {len(roles)} 个角色的提示词、工具可见范围和估值角色续聊。")
        (root / "AGENTS.md").write_text("此内容不得进入连通测试或投研评审。", encoding="utf-8")
        await turn(probe=True)
        print("模型连通测试仅发送固定短句，未包含上下文、工具或 Skill。")
        first = await turn(review=True)
        second = await turn(review=True)
        if len({session, first, second}) != 3:
            raise RuntimeError("投研评审复用了其他会话")
        print("两次投研评审分别使用新会话，仅发送指定评审内容，未包含其他上下文、工具或 Skill。")
        print(f"已执行 {len(preset.SKILLS)} 项 Skill 和 {len(CASES)} 个只读 MCP 替身，无需审批。")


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
        except (OSError, RuntimeError, ValueError, LookupError, subprocess.SubprocessError):
            raise SystemExit("离线 DSH 验证未通过，请核对沙箱和 DSH SDK 版本") from None
        finally:
            os.chdir(previous)
    print("通过。已禁用全部网络，验证 GPT 凭据隔离、DSH 分块回复、用量累计和跨进程续聊。")


if __name__ == "__main__":
    main()
