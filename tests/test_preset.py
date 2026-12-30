"""Offline composition checks and a local, model-free Cordis hook harness."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from equity_agent_lab.workbench import agents, research_cli, runtime
from equity_agent_lab.workbench.preset import SKILLS, build_patch, desktop_gpt

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "integrations/dsh/research-policy.mjs"


class ReviewRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_independent_reviews_require_controlled_prompts_and_fresh_sessions(self):
        prompt = "投研评审：多头\n核对证据 E1"
        with patch.object(runtime, "_launch") as launch:
            for text, resume, probe in ((prompt, "old", False), (prompt, None, True),
                                        ("不要调用工具。请仅回复 EAL_a1b2c3d4", None, True),
                                        ("投研评审：  ", None, False), ("一般请求", None, False)):
                with self.subTest(text=text), self.assertRaises(ValueError):
                    await runtime.run(text, resume, None, None, review=True, probe=probe)
            launch.assert_not_called()

    async def test_review_overlay_contains_only_prompt_digest_and_uses_disposable_empty_workspace(self):
        prompt = "投研评审：空头\n核对证据 E2"
        digest = hashlib.sha256(prompt.encode()).hexdigest()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "integrations").symlink_to(ROOT / "integrations", target_is_directory=True)
            with self.assertRaises(ValueError):
                build_patch(root, probe=True, review_sha256=digest)
            with self.assertRaises(ValueError):
                build_patch(root, review_sha256="invalid")

            async def verify(args, env, params, text, resume, emit, approve, timeout, *, probe, review):
                self.assertTrue(review)
                self.assertFalse(probe)
                self.assertIsNone(resume)
                self.assertEqual(text, prompt)
                workspace = Path(params["cwd"])
                self.assertEqual(workspace.parent, Path(env["TMPDIR"]))
                self.assertEqual(list(workspace.iterdir()), [])
                overlay = Path(args[-1]).read_text()
                self.assertNotIn("空头", overlay)
                self.assertNotIn("mcp-server-equity-lab", overlay)
                rows = json.loads(overlay)
                main = {row["id"]: row for row in rows if "id" in row}
                inserted = {item["id"]: item for row in rows for item in row.get("insert", [])}
                self.assertEqual(inserted["equity-research-policy"]["config"], {"reviewSha256": digest})
                self.assertEqual(inserted["preset-equity-review"]["config"]["plugins"], [])
                for name in ("agent-instructions", "skill-filesystem", "tool-skill", "mcp-manager", "llm-retry"):
                    self.assertTrue(main[name]["disabled"])

            with patch.object(runtime, "ROOT", root), patch.object(runtime, "_execute", verify), \
                    patch.object(runtime, "_launch", return_value=([], {}, {})), \
                    patch("equity_agent_lab.workbench.preset.validate_skills", side_effect=AssertionError):
                await runtime.run(prompt, None, None, None, review=True)
            self.assertEqual(list((root / "tmp").iterdir()), [])


class PresetTests(unittest.TestCase):
    def test_local_gpt_pin_allows_no_credentials_urls_or_other_providers(self):
        spec = {"id": "gpt-example", "contextWindow": 8000, "maxTokens": 500}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "data/desktop-gpt.json"
            path.parent.mkdir()
            self.assertIsNone(desktop_gpt(root))
            for change in ({"id": "other"}, {"apiKey": "private"}, {"contextWindow": True},
                           {"maxTokens": 9000}, {"baseURL": "https://invalid.example"}):
                path.write_text(json.dumps({**spec, **change}))
                with self.assertRaises(ValueError):
                    desktop_gpt(root)
            path.write_text(json.dumps(spec))
            with patch.object(Path, "home", return_value=root):
                rows = json.loads(build_patch(ROOT, gpt=desktop_gpt(root)))
            host = {r["id"]: r for r in rows if "id" in r}
            self.assertTrue(host["credentials"]["disabled"])
            providers = host["llm-pi-ai"]["config"]["providers"]
            self.assertEqual(list(providers), ["openai"])
            self.assertEqual(providers["openai"]["models"][0]["id"], spec["id"])
            self.assertNotIn("baseURL", providers["openai"])
            self.assertNotIn("desktop-gpt.mjs", build_patch(ROOT))

    def test_only_project_skills_and_read_only_cli_are_composed(self):
        with patch.dict(os.environ, {"EAL_DSH_PATCH": "/untrusted", "API_KEY": "not-a-real-key"}):
            rendered = build_patch(ROOT)
        self.assertEqual(rendered, build_patch(ROOT))
        for text in ("not-a-real-key", "/untrusted", "--desktop", "tool-bash", "tool-fs", "tool-web"):
            self.assertNotIn(text, rendered)
        rows = json.loads(rendered)
        host = {r["id"]: r for r in rows if "id" in r}
        inserted = {r["id"]: r for patch_row in rows for r in patch_row.get("insert", [])}
        self.assertEqual(host["agent-preset-registry"]["config"]["default"], "equity-research")
        self.assertEqual(host["approval"]["config"]["policy"], "ask")
        self.assertEqual(host["sandbox-policy"]["config"]["mode"], "read-only")
        self.assertEqual(set(host["permission"]["config"]["presets"]), {"read-only"})
        for name in ("standard", "ptc", "minimal", "cordis", "chat"):
            self.assertTrue(host["preset-" + name]["disabled"])
        self.assertEqual(inserted["equity-research-policy"]["name"], HOOK.as_uri())
        preset = inserted["preset-equity-research"]["config"]
        self.assertEqual(preset["id"], "equity-research")
        plugins = {p["id"]: p for p in preset["plugins"]}
        self.assertEqual(set(plugins), {"persona", "skill-filesystem", "tool-skill", "time-context"})
        roots = [str(ROOT / ".agents/skills")]
        self.assertEqual(inserted["equity-research-policy"]["config"],
                         {"skills": list(SKILLS), "tools": list(agents.TOOLS),
                          "cli": {"root": str(ROOT), "commands": research_cli.TOOLS}})
        self.assertEqual(plugins["skill-filesystem"]["config"], {
            "includeDefaultRoots": False, "customSkillDirs": roots, "watch": False})
        for skill in ("stock-analysis", "strategy-research", "investing-industry-research",
                      "investing-company-research", "prior_plans"):
            self.assertIn(skill, plugins["persona"]["config"]["prefix"])
        for key in ("mcp-manager", "mcp-resources"):
            self.assertTrue(host[key]["disabled"])
        for forbidden in ("mcp-server", "workbench.mcp", "127.0.0.1", "mcp__"):
            self.assertNotIn(forbidden, rendered)

    def test_fresh_checkout_never_reads_legacy_skill_links(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "project"
            shutil.copytree(ROOT / ".agents/skills", root / ".agents/skills")
            shutil.copytree(ROOT / "integrations", root / "integrations")
            clean = build_patch(root)
            (root / ".dsh").mkdir()
            (root / ".dsh/skills").symlink_to(root / "absent", target_is_directory=True)
            self.assertEqual(build_patch(root), clean)
            self.assertNotIn(str(root / ".dsh/skills"), clean)
            self.assertNotIn(str(ROOT / ".agents/skills"), clean)

    def test_missing_project_content_never_falls_back_to_standard_preset(self):
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(ValueError):
            build_patch(Path(directory))

    def test_connectivity_probe_skips_project_and_personal_content(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "integrations").symlink_to(ROOT / "integrations", target_is_directory=True)
            gpt = {"id": "gpt-example", "contextWindow": 4096, "maxTokens": 1024}
            with patch("equity_agent_lab.workbench.preset.validate_skills", side_effect=AssertionError), \
                    patch.object(Path, "home", return_value=root):
                overlay = build_patch(root, gpt=gpt, probe=True)
            self.assertNotIn("mcp-server-equity-lab", overlay)
            self.assertNotIn("investing-", overlay)
            rows = json.loads(overlay)
            main = {row["id"]: row for row in rows if "id" in row}
            for name in ("agent-instructions", "skill-filesystem", "tool-skill", "mcp-manager", "credentials"):
                self.assertTrue(main[name]["disabled"])
            self.assertFalse(main["system-prompt"]["config"]["includeRuntimeContext"])
            self.assertEqual(main["agent-preset-registry"]["config"]["default"], "equity-probe")
            inserted = {item["id"]: item for row in rows for item in row.get("insert", [])}
            self.assertEqual(inserted["preset-equity-probe"]["config"]["plugins"], [])
            self.assertTrue(inserted["equity-research-policy"]["config"]["probe"])
            self.assertEqual(set(inserted), {"preset-equity-probe", "equity-research-policy",
                                              "equity-gpt-credentials"})

    @unittest.skipUnless(shutil.which("node"), "需要本地 Node 运行原生 Hook 测试")
    def test_native_hooks_gate_tools_and_reject_inventory_drift(self):
        script = """
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { apply as configure } from "./integrations/dsh/research-policy.mjs";
const apply = (ctx, options) => configure(ctx, {cli: {root:process.cwd(),commands:COMMANDS}, ...options});
const handlers = new Map();
const quote = {symbol:"600519.SH", scope:"quote"};
const backtest = {symbol:"000001.SZ", strategy_id:"a".repeat(64), start:"2025-01-06", end:"2025-01-17"};
const cases = {
  records:{}, strategies:{},
  stock_lookup:{name:"贵州茅台"}, stock_research:quote, stock_backtest:backtest,
};
const prefix = "eal_";
const names = Object.keys(cases).map(x => prefix + x);
const tools = [...names, "skill"].map(name => ({name}));
const project = ["strategy-research", "stock-analysis"];
const skills = project.map(name => ({name}));
const ctx = {
  on: (name, callback) => handlers.set(name, callback),
  tools: {register: () => {}, getAll: () => tools},
  skills: {list: async () => skills},
};
for (const invalid of [undefined, [], ["unlisted"], ["stock-analysis","stock-analysis"]]) {
  assert.throws(() => apply(ctx, {skills: invalid, tools:Object.keys(cases)}));
}
for (const invalid of [undefined, [], ["shell"], ["records", "records"], ["skill"], [["records"]]]) {
  assert.throws(() => apply(ctx, {skills: project, tools:invalid}));
}
apply(ctx, {skills:project, tools:Object.keys(cases)});
const created = () => handlers.get("agent/created")({ agent: {} });
await created();
tools.push({name:"bash"});
await assert.rejects(created());
tools.pop();
tools.pop();
await assert.rejects(created());
tools.push({name:"skill"});
skills.push({name:"outside"});
await assert.rejects(created());
skills.pop();

const gate = (name, args, prior="allow") => handlers.get("tools/pre-execute")(
  {name, arguments: args}, async () => ({kind:prior})).then(d => d.kind);
for (const name of ["stock-analysis", "strategy-research"]) {
  assert.equal(await gate("skill", {name}), "allow");
}
for (const [method,args] of Object.entries(cases)) {
  const name = prefix + method;
  assert.equal(await gate(name, args), "allow");
  assert.equal(await gate(name, args, "deny"), "deny");
  assert.equal(await gate(name, args, "ask"), "ask");
  assert.equal(await gate(name, {...args, path:"outside"}), "deny");
}
assert.equal(await gate(prefix+"stock_research", {scope:"brief",symbol:"600519"}),"allow");
assert.equal(await gate(prefix+"stock_research", {scope:"brief",symbol:"600519",end:"2025-01-01"}),"deny");
for (const scope of ["overview","quote","history","financials","announcements","originals","news","valuation"]) {
  assert.equal(await gate(prefix+"stock_research", {scope,symbol:"600519"}),"allow");
  assert.equal(await gate(prefix+"stock_research", {scope,symbol:"600519",period:"2024-12-31"}),
               scope === "financials" ? "allow" : "deny");
}
for (const name of ["", " ", "../other", "https://example.org", "example.org", null, 42]) {
  assert.equal(await gate(prefix+"stock_lookup", {name}),"deny");
}
for (const patch of [{scope:"raw"},{symbol:"sh600519"},{symbol:"600519.SZ"},{start:"2025-02-30"},{period:2023},
                     {url:"bad"},{symbol:600519},{start:"2025-02-01",end:"2025-01-01"}]) {
  assert.equal(await gate(prefix+"stock_research", {...quote,...patch}),"deny");
}
for (const patch of [{strategy_id:"A".repeat(64)},{save:true},{symbol:"600519.HK"},
                     {start:"2026-01-01"},{end:"2025-01-00"}]) {
  assert.equal(await gate(prefix+"stock_backtest", {...backtest,...patch}),"deny");
}
const investing = ["investing-valuation", "investing-options", "investing-company-research",
  "investing-market-data", "investing-commodity-futures", "investing-industry-research"];
assert.equal(await gate("skill", {name:investing[0]}), "deny");
apply(ctx, {skills:[...project, ...investing], tools:Object.keys(cases)});
await assert.rejects(created());
skills.push(...investing.map(name => ({name})));
await created();
for (const name of investing) assert.equal(await gate("skill", {name}), "allow");
for (const name of ["bash","edit","web_fetch","plugin_manager","eal_send",
                    "mcp__equity-desktop__stop","mcp__other__records"]) {
  assert.equal(await gate(name, {}), "deny");
}
assert.equal(await gate("skill", {name:"other"}), "deny");
assert.equal(await gate("skill", {name:"stock-analysis",path:"outside"}), "deny");
assert.equal(await gate(prefix+"sample", {mode:"single",strategy_id:"a".repeat(64)}), "deny");
assert.equal(await gate(prefix+"replay", {}), "deny");

// Quote-only turns keep the role inventory, but cannot execute its other tools.
const full = {skills:[...project, ...investing], tools:Object.keys(cases)};
assert.throws(() => apply(ctx, {...full, quoteOnly:"true"}));
apply(ctx, {...full, quoteOnly:true});
await created();
assert.equal(await gate("skill", {name:"stock-analysis"}), "deny");
for (const [method,args] of Object.entries(cases)) {
  assert.equal(await gate(prefix+method, args),
    ["stock_lookup", "stock_research"].includes(method) ? "allow" : "deny");
}
for (const scope of ["brief","overview","history","financials","announcements","originals","news","valuation"]) {
  assert.equal(await gate(prefix+"stock_research", {...quote, scope}), "deny");
}
assert.equal(await gate(prefix+"stock_research", {...quote, symbol:"invalid"}), "deny");
assert.equal(await gate(prefix+"stock_research", quote, "deny"), "deny");
apply(ctx, {...full, previewOnly:true});
await created();
assert.equal(await gate("skill", {name:"strategy-research"}), "allow");
assert.equal(await gate("skill", {name:"stock-analysis"}), "deny");
for (const [method,args] of Object.entries(cases)) {
  assert.equal(await gate(prefix+method, args), "deny");
}
// Restrict model-visible schema and independently gate direct execution.
const role = {skills:[...project, ...investing], tools:["stock_lookup","stock_research"]};
apply(ctx, role);
const restrict = ({deny}) => {
  for (const name of deny) tools.splice(tools.findIndex(item => item.name === name),1);
};
await handlers.get("agent/created")({agent: {ctx:{tools:{restrict}}}});
assert.deepEqual(tools.map(t => t.name).sort(), ["skill", prefix+"stock_lookup", prefix+"stock_research"].sort());
for (const [method,args] of Object.entries(cases)) {
  assert.equal(await gate(prefix+method, args), role.tools.includes(method) ? "allow" : "deny");
}
assert.equal(await gate("skill", {name:"investing-valuation"}), "allow");
apply(ctx, {probe:true});
await assert.rejects(created());
tools.length = 0;
await assert.rejects(created());
skills.length = 0;
await created();
assert.equal(await gate("skill", {name:"stock-analysis"}), "deny");
assert.equal(await gate(prefix+"records", {}), "deny");
const block = {type:"text", text:"不要调用工具。请仅回复 EAL_1234abcd"};
const message = {role:"user", source:{kind:"user"}, content:[block]};
const attempt = (overrides = {}) => handlers.get("llm/stream")(
  {messages:[message], ...overrides}, () => "ok");
for (const invalid of [{tools:[{}]}, {toolHistory:{updates:[{}]}}, {system:"private"},
  {messages:[message,message]}, {messages:[{...message, content:[{...block, text:"private"}]}]},
  {messages:[{...message, content:[{...block, file:"private"}]}]}]) {
  assert.throws(() => attempt(invalid));
}
assert.equal(attempt(), "ok");
assert.throws(() => attempt());

const text = "投研评审：合成论点";
const reviewSha256 = createHash("sha256").update(text).digest("hex");
assert.throws(() => apply(ctx, {probe:true, reviewSha256}));
assert.throws(() => apply(ctx, {reviewSha256:"invalid"}));
apply(ctx, {reviewSha256});
skills.push({name:"stock-analysis"});
await assert.rejects(created());
skills.pop();
tools.push({name:"skill"});
await assert.rejects(created());
tools.pop();
await created();
assert.equal(await gate("skill", {name:"stock-analysis"}), "deny");
assert.equal(await gate(prefix+"records", {}), "deny");
assert.throws(() => attempt());  // A valid probe must not count as a review.
block.text = text + "未授权内容";
assert.throws(() => attempt());
block.text = text;
for (const invalid of [{tools:[{}]}, {toolHistory:{tools:[{}]}}, {system:"private"},
  {messages:[message,message]}, {messages:[{...message,content:[block,block]}]}]) {
  assert.throws(() => attempt(invalid));
}
assert.equal(attempt(), "ok");
assert.throws(() => attempt());
"""
        script = "const COMMANDS=" + json.dumps(research_cli.TOOLS) + ";\n" + script
        completed = subprocess.run([shutil.which("node"), "--input-type=module", "-"],
                                   input=script, text=True, capture_output=True, check=False, cwd=ROOT,
                                   env={"PATH": os.defpath}, timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout, "")
        self.assertEqual(completed.stderr.splitlines(), ["EAL_POLICY_READY_V1"] * 5
                         + ["EAL_PROBE_READY_V1", "EAL_REVIEW_READY_V1"])

    @unittest.skipUnless(shutil.which("node"), "需要 Node 验证实际 CLI 进程")
    def test_cli_rechecks_scope_and_never_passes_credentials_or_process_diagnostics(self):
        with tempfile.TemporaryDirectory(prefix="project with spaces ") as folder:
            root = Path(folder).resolve()
            python = root / ".venv/bin/python"
            python.parent.mkdir(parents=True)
            python.symlink_to(sys.executable)
            package = root / "equity_agent_lab/workbench"
            package.mkdir(parents=True)
            for path in (package.parent, package):
                (path / "__init__.py").touch()
            (package / "research_cli.py").write_text("""
import json, os, sys
from pathlib import Path
if sys.argv[1] == "records":
    raise SystemExit("private diagnostic")
if sys.argv[1] == "strategies":
    print("private non-JSON")
else:
    print(json.dumps([sys.argv[1:], str(Path.cwd()), os.getenv("PRIVATE_MARKER"), os.getenv("DSH_HOME")]))
""")
            script = """
import assert from "node:assert/strict";
import {apply} from "./integrations/dsh/research-policy.mjs";
const tools = new Map();
const ctx = {tools: {register: t => tools.set(t.name, t)}, on: () => {}};
const options = {cli: CLI, skills: ["stock-analysis"], tools: Object.keys(CLI.commands)};
apply(ctx, options);
const run = (name, args={}) => tools.get("eal_" + name).execute(args, {});
assert.equal(tools.size, 5);
const args = {symbol:"600519.SH", strategy_id:"a".repeat(64), start:"2025-01-06", end:"2025-01-17"};
const receipt = JSON.parse(await run("stock_backtest", args));
assert.deepEqual(receipt, [["stock_backtest","--symbol",args.symbol,"--strategy-id",args.strategy_id,
                            "--start",args.start,"--end",args.end], CLI.root, null, null]);
for (const name of ["records", "strategies"]) {
  await assert.rejects(run(name), err => err.message.startsWith("研究命令未完成") &&
    !err.message.includes(CLI.root) && !err.message.includes("private"));
}
for (const bad of [{...args, save:"yes"},{...args, symbol:"600519; invalid"},{...args, path:"../secret"}]) {
  await assert.rejects(run("stock_backtest", bad), /权限/);
}
apply(ctx, {...options, tools:["stock_research"]});
await assert.rejects(run("stock_backtest", args), /权限/);
apply(ctx, {...options, quoteOnly:true});
await assert.rejects(run("stock_research", {symbol:args.symbol,scope:"brief"}), /权限/);
apply(ctx, {...options, previewOnly:true});
await assert.rejects(run("records"), /权限/);
"""
            config = {"root": str(root), "commands": research_cli.TOOLS}
            subprocess.run([shutil.which("node"), "--input-type=module", "-"], cwd=ROOT,
                           env={"PATH": os.defpath, "PRIVATE_MARKER": "private", "DSH_HOME": "unused"},
                           input="const CLI=" + json.dumps(config) + ";\n" + script,
                           text=True, check=True, stderr=subprocess.PIPE, timeout=15)
