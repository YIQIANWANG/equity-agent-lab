"""Select every packaged Desktop preset on a disposable, network-denied DSH host."""
import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from verify_dsh import ADAPTER, PATH, ROOT, SANDBOX

from equity_agent_lab.workbench import agents


async def check(directory, binary):
    home = directory / "home"
    home.mkdir()
    (directory / ".git").mkdir()
    skill = directory / ".agents/skills/desktop-fixture"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: desktop-fixture\ndescription: fixture\n---\nEAL_DESKTOP_SKILL_OK\n")
    source = ROOT / "integrations/dsh/equity-presets"
    checkout = directory / "project copy"
    local = checkout / source.relative_to(ROOT)
    shutil.copytree(source, local)
    shutil.copytree(ROOT / "agents", checkout / "agents")
    roles = agents.catalog()
    specialists = roles[agents.DEFAULT_AGENT]["children"]
    # A prompt edit after installation must be visible on the next host boot.
    edit = checkout / "agents" / specialists[0] / "prompt.md"
    edit.write_text("EAL_RELOAD_PROJECT_PROMPT " + edit.read_text())
    roles = agents.catalog(checkout)
    env = {"PATH": PATH, "HOME": str(home), "DSH_HOME": str(home),
           "DSH_PRIMARY_RUNTIME": "", "TMPDIR": str(directory)}
    prepare = await asyncio.create_subprocess_exec(
        *SANDBOX, binary, "sdk-preset", "--dump-config", cwd=directory, env=env,
        stdout=asyncio.subprocess.DEVNULL)
    if await asyncio.wait_for(prepare.wait(), 30):
        raise RuntimeError("无法初始化隔离的 DSH profile")
    profile = home / "profiles/sdk-preset"
    (profile / "node_modules").mkdir(exist_ok=True)
    (profile / "node_modules/equity-lab-presets").symlink_to(local, target_is_directory=True)
    package = profile / "package.json"
    config = json.loads(package.read_text())
    config["dsh"]["profile"]["bundles"].append("equity-lab-presets")
    package.write_text(json.dumps(config))
    (directory / "AGENTS.md").write_text("EAL_PROJECT_INSTRUCTIONS")
    (directory / "data/reports").mkdir(parents=True)
    (directory / ".venv").symlink_to(ROOT / ".venv", target_is_directory=True)
    shutil.copytree(ROOT / "equity_agent_lab", directory / "equity_agent_lab",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(ROOT / "examples/strategies", directory / "examples/strategies")
    choices = json.dumps(["eal-" + key for key in specialists])
    for key in specialists:
        role = roles[key]
        plugin = directory / (key + ".mjs")
        marker = "EAL_DESKTOP_ROLE_OK"
        report = "data/reports/" + key + ".md"
        requests = [["skill", {"name": "desktop-fixture"}],
                    ["write", {"file_path": report, "content": "# 测试成品\n\n离线核对 " + key}]]
        source = f"const REQUESTS={json.dumps(requests)}, CHOICES={choices}, ROLES={{}};\n"
        source += ADAPTER.replace('async *stream(id, request) {', '''
      async *stream(id, request) {
      const names = request.tools.map(t => t.name);
      const required = ["skill","bash","read","write","edit","subagent","web_fetch"];
      if (!required.every(n => names.includes(n))) throw Error("missing " + required.filter(n=>!names.includes(n)));
      const spawn = request.tools.find(t => t.name === "subagent");
      const allowed = spawn.parameters.properties.agent_preset.enum;
      if (JSON.stringify(allowed) !== JSON.stringify(CHOICES)) throw Error("unexpected subagent choices");
      const instructions = JSON.stringify(request.messages);
      if (instructions.includes("EAL_PROJECT_INSTRUCTIONS") && instructions.includes("shared_reports")
          && instructions.includes("equity_agent_lab.workbench.research_cli")
          && instructions.includes(''' + json.dumps(role["prompt"][:12]) + ''')) {
        process.stderr.write("EAL_DESKTOP_ROLE_OK\\n")
      }
      ''')
        plugin.write_text(source)
        overlay = directory / (key + ".yml")
        rows = [{"id": "agent-preset-registry", "config":{"default":"eal-"+key}},
                {"id": "session-title-llm", "disabled": True},
                {"insert":[{"id":"fixture", "name":plugin.as_uri(), "inject":["llm"]}]}]
        overlay.write_text(json.dumps(rows))
        frames = [
            ("initialize", {"cwd": str(directory), "provider": "eal-offline-fixture","model": "research"}),
            ("session/prompt", {"sessionId": key,"contentBlocks": [{"type":"text","text":"核对角色"}]}),
            ("session/wait", {"sessionId": key}), ("shutdown", {})]
        proc = await asyncio.create_subprocess_exec(
            *SANDBOX, binary, "--profile", "sdk-preset", "--patch", str(overlay),
            env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            cwd=directory, limit=8*1024*1024)
        loaded = completed = False
        log = asyncio.create_task(proc.stderr.read())
        try:
            for i,(method,params) in enumerate(frames,1):
                rpc = {"jsonrpc": "2.0","id": i,"method": method,"params": params}
                proc.stdin.write((json.dumps(rpc)+"\n").encode())
                await proc.stdin.drain()
                while True:
                    response = json.loads(await asyncio.wait_for(proc.stdout.readline(),30))
                    event = response.get("params", {}).get("event", {})
                    if event.get("type") == "tool/result":
                        loaded |= "EAL_DESKTOP_SKILL_OK" in str(event["data"]["message"])
                    if event.get("type") == "turn/end":
                        completed = event["data"]["reason"]["kind"] == "completed"
                    if response.get("id") == i and "method" not in response:
                        if "error" in response:
                            raise RuntimeError("离线预设验证失败 " + method)
                        break
            proc.stdin.close()
            await asyncio.wait_for(proc.wait(),10)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        if not completed or not loaded or proc.returncode or marker.encode() not in await log:
            raise RuntimeError("DSH 未装配指定的预设 " + key)
        if key not in (directory / report).read_text():
            raise RuntimeError("未能写入隔离目录")
        print(key, "通过")

    # macOS cannot nest a second Seatbelt shell under the deny-network host.
    # Exercise the very same CLI in a fresh network-denied subprocess instead.
    def command(module, *args):
        output = subprocess.check_output(
            [*SANDBOX, str(directory / ".venv/bin/python"), "-B", "-m",
             "equity_agent_lab.workbench." + module, *args], cwd=directory, env=env, timeout=20)
        return json.loads(output)

    versions = command("research_cli", "strategies")
    if ({row["name"] for row in versions} != {"one-down", "three-down"}
            or command("research_cli", "records")["records"] or (directory / "data/lab.sqlite3").exists()):
        raise RuntimeError("桌面只读查询未通过空库验证")

    def shared(*args):
        return command("shared_reports", *args)

    saved = shared("save", report, "--title", "离线核对", "--summary", "测试简评",
                   "--evidence-date", "2025-01-02", "--source", "测试材料", "--authorized")
    if shared("list") != [saved] or key not in shared("show", saved["id"])["excerpt"]:
        raise RuntimeError("隔离报告入库失败")
    exported = shared("export", saved["id"])
    if key not in (directory / exported["path"]).read_text():
        raise RuntimeError("隔离报告导出失败")
    print("桌面只读命令、成品入库、工作台文档和 Markdown 导出通过")


if __name__ == "__main__":
    if sys.platform != "darwin" or not shutil.which("dsh", path=PATH):
        raise SystemExit("此验证需要 DSH CLI 和 macOS 沙箱")
    scratch = ROOT / "tmp"
    if scratch.is_symlink():
        raise SystemExit("临时目录不能是软链接")
    scratch.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="desktop-", dir=scratch) as path:
        asyncio.run(check(Path(path), shutil.which("dsh", path=PATH)))
