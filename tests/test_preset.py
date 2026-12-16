"""Offline composition checks and a local, model-free Cordis hook harness."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from equity_agent_lab.workbench import runtime
from equity_agent_lab.workbench.preset import build_patch, desktop_gpt, linked_skills
from scripts.link_investing import SKILLS, link_skills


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
                    patch("equity_agent_lab.workbench.preset.linked_skills", side_effect=AssertionError):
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

    def test_only_project_skills_explicit_links_and_non_desktop_stdio_are_composed(self):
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
        extension = linked_skills(ROOT)
        roots = [str(ROOT / ".agents/skills")]
        if extension:
            roots.append(str(ROOT / ".dsh/skills"))
        self.assertTrue(set(extension) <= set(SKILLS))
        self.assertEqual(inserted["equity-research-policy"]["config"], {"investing": extension})
        self.assertEqual(plugins["skill-filesystem"]["config"], {
            "includeDefaultRoots": False, "customSkillDirs": roots, "watch": False})
        for skill in ("stock-analysis", "strategy-research", "investing-industry-research",
                      "investing-company-research", "prior_plans"):
            self.assertIn(skill, plugins["persona"]["config"]["prefix"])
        self.assertEqual(inserted["mcp-server-equity-lab"]["config"], {
            "serverName": "equity-lab", "transport": "stdio", "command": str(ROOT / ".venv/bin/python"),
            "cwd": str(ROOT), "args": ["-B", "-m", "equity_agent_lab.workbench.mcp"]})

    def test_fresh_checkout_and_only_explicitly_linked_investing_skills(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "project"
            root.mkdir()
            for folder in (".agents", "integrations"):
                (root / folder).symlink_to(ROOT / folder, target_is_directory=True)
            self.assertEqual(linked_skills(root), [])
            self.assertNotIn(str(root / ".dsh/skills"), build_patch(root))
            source = Path(directory) / "personal"
            for name in SKILLS:
                item = source / name / "SKILL.md"
                item.parent.mkdir(parents=True)
                item.write_text(f"---\nname: {name}\ndescription: fixture\n---\nHello")
            link_skills(source, root)
            self.assertEqual(linked_skills(root), sorted(SKILLS))
            self.assertIn(str(root / ".dsh/skills"), build_patch(root))
            self.assertNotIn(str(source), build_patch(root))
            (root / ".dsh/skills" / SKILLS[0]).unlink()
            self.assertEqual(linked_skills(root), sorted(SKILLS[1:]))
            (root / ".dsh/skills/unlisted.md").touch()
            with self.assertRaises(ValueError):
                build_patch(root)

    def test_reject_wrong_target_frontmatter_or_redirected_skill_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dest = root / ".dsh/skills"
            dest.mkdir(parents=True)
            target = root / SKILLS[1]
            target.mkdir()
            entry = target / "SKILL.md"
            entry.write_text("---\nname: outside\n---\n")
            link = dest / SKILLS[0]
            link.symlink_to(target, target_is_directory=True)
            with self.assertRaises(ValueError):
                linked_skills(root)
            link.rename(dest / SKILLS[1])
            with self.assertRaises(ValueError):
                linked_skills(root)
            entry.unlink()
            entry.symlink_to(ROOT / ".agents/skills/stock-analysis/SKILL.md")
            with self.assertRaises(ValueError):
                linked_skills(root)

    def test_missing_project_content_never_falls_back_to_standard_preset(self):
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(ValueError):
            build_patch(Path(directory))

    def test_connectivity_probe_skips_project_and_personal_content(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "integrations").symlink_to(ROOT / "integrations", target_is_directory=True)
            gpt = dict(id="gpt-example", contextWindow=4096, maxTokens=1024)
            with patch("equity_agent_lab.workbench.preset.linked_skills", side_effect=AssertionError), \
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
import { apply } from "./integrations/dsh/research-policy.mjs";
const handlers = new Map();
const quote = {symbol:"600519.SH", scope:"quote"};
const backtest = {symbol:"000001.SZ", strategy_id:"a".repeat(64), start:"2025-01-06", end:"2025-01-17"};
const cases = {
  records:{}, replay:{}, strategies:{}, sample:{mode:"portfolio",strategy_id:"a".repeat(64)},
  stock_lookup:{name:"贵州茅台"}, stock_research:quote, stock_backtest:backtest,
};
const prefix = "mcp__equity-lab__";
const names = Object.keys(cases).map(x => prefix + x);
const tools = [...names, "skill"].map(name => ({name}));
const skills = ["strategy-research", "stock-analysis"].map(name => ({name}));
const ctx = {
  on: (name, callback) => handlers.set(name, callback),
  tools: {getAll: () => tools},
  skills: {list: async () => skills},
};
apply(ctx);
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
for (const scope of ["overview","quote","history","financials","announcements","news","valuation"]) {
  assert.equal(await gate(prefix+"stock_research", {scope,symbol:"600519",period:"2024-12-31"}),"allow");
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
const investing = ["investing-valuation", "investing-options"];
assert.equal(await gate("skill", {name:investing[0]}), "deny");
assert.throws(() => apply(ctx, {investing:["outside"]}));
apply(ctx, {investing});
await assert.rejects(created());
skills.push(...investing.map(name => ({name})));
await created();
for (const name of investing) assert.equal(await gate("skill", {name}), "allow");
for (const name of ["bash","edit","web_fetch","plugin_manager","mcp__equity-lab__send",
                    "mcp__equity-desktop__stop","mcp__other__records"]) {
  assert.equal(await gate(name, {}), "deny");
}
assert.equal(await gate("skill", {name:"other"}), "deny");
assert.equal(await gate("skill", {name:"stock-analysis",path:"outside"}), "deny");
assert.equal(await gate("mcp__equity-lab__sample", {mode:"online",strategy_id:"a".repeat(64)}), "deny");
assert.equal(await gate("mcp__equity-lab__sample", {mode:"single",strategy_id:"../other"}), "deny");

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
        completed = subprocess.run([shutil.which("node"), "--input-type=module", "-"],
                                   input=script, text=True, capture_output=True, cwd=ROOT,
                                   env={"PATH": os.defpath}, timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout, "")
        self.assertEqual(completed.stderr.splitlines(), ["EAL_POLICY_READY_V1"] * 2
                         + ["EAL_PROBE_READY_V1", "EAL_REVIEW_READY_V1"])
