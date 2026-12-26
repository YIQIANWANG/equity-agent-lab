"""Select every packaged Desktop preset on a disposable, network-denied DSH host."""
import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

from verify_dsh import ADAPTER, PATH, ROOT, SANDBOX

from equity_agent_lab.workbench import agents, desktop_bundle


async def check(directory, binary):
    home = directory / "home"
    home.mkdir()
    (directory / ".git").mkdir()
    skill = directory / ".agents/skills/desktop-fixture"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: desktop-fixture\ndescription: fixture\n---\nEAL_DESKTOP_SKILL_OK\n")
    bundle = desktop_bundle.TARGET / "cordis.patch.yml"
    if bundle.read_text() != desktop_bundle.render():
        raise ValueError("请重新生成预设包")
    for key, role in agents.catalog().items():
        plugin = directory / (key + ".mjs")
        marker = "EAL_DESKTOP_ROLE_OK"
        source = 'const REQUESTS=[["skill",{"name":"desktop-fixture"}]], ROLES={};\n' + ADAPTER.replace('async *stream(id, request) {', '''
      async *stream(id, request) {
      if (JSON.stringify(request.messages.filter(m => m.role === "system")).includes(''' + json.dumps(role["prompt"][:12]) + ''')) {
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
            *SANDBOX, binary, "--profile", "sdk-preset", "--patch", str(bundle), "--patch", str(overlay),
            env={"PATH": PATH, "HOME": str(home), "DSH_HOME": str(home), "DSH_PRIMARY_RUNTIME": "", "TMPDIR": str(directory)},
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
                        loaded = "EAL_DESKTOP_SKILL_OK" in str(event["data"]["message"])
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
        print(key, "通过")


if __name__ == "__main__":
    if sys.platform != "darwin" or not shutil.which("dsh", path=PATH):
        raise SystemExit("此验证需要 DSH CLI 和 macOS 沙箱")
    scratch = ROOT / "tmp"
    scratch.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="desktop-", dir=scratch) as path:
        asyncio.run(check(Path(path), shutil.which("dsh", path=PATH)))
