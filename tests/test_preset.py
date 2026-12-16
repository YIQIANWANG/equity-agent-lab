"""Offline composition checks and a local, model-free Cordis hook harness."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from equity_agent_lab.workbench.preset import build_patch, desktop_gpt


ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "integrations/dsh/research-policy.mjs"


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

    def test_only_project_skills_and_non_desktop_stdio_are_composed(self):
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
        self.assertEqual(plugins["skill-filesystem"]["config"], {
            "includeDefaultRoots": False, "customSkillDirs": [str(ROOT / ".agents/skills")], "watch": False})
        for skill in ("stock-analysis", "strategy-research"):
            self.assertIn(skill, plugins["persona"]["config"]["prefix"])
        self.assertEqual(inserted["mcp-server-equity-lab"]["config"], {
            "serverName": "equity-lab", "transport": "stdio", "command": str(ROOT / ".venv/bin/python"),
            "cwd": str(ROOT), "args": ["-B", "-m", "equity_agent_lab.workbench.mcp"]})

    def test_missing_project_content_never_falls_back_to_standard_preset(self):
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(ValueError):
            build_patch(Path(directory))

    @unittest.skipUnless(shutil.which("node"), "需要本地 Node 运行原生 Hook 测试")
    def test_native_hooks_gate_tools_and_reject_inventory_drift(self):
        script = """
import assert from "node:assert/strict";
import { apply } from "./integrations/dsh/research-policy.mjs";
const handlers = new Map();
const names = ["records", "replay", "sample", "strategies"].map(x => "mcp__equity-lab__" + x);
const tools = [...names, "skill"].map(name => ({name}));
const skills = ["strategy-research", "stock-analysis"].map(name => ({name}));
apply({
  on: (name, callback) => handlers.set(name, callback),
  tools: {getAll: () => tools},
  skills: {list: async () => skills},
});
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

const gate = (name, args, prior="allow") => handlers.get("tools/pre-execute")(
  {name, arguments: args}, async () => ({kind:prior})).then(d => d.kind);
for (const name of ["stock-analysis", "strategy-research"]) {
  assert.equal(await gate("skill", {name}), "allow");
}
for (const name of names) {
  const args = name.endsWith("__sample") ? {mode:"portfolio",strategy_id:"a".repeat(64)} : {};
  assert.equal(await gate(name, args), "ask");
  assert.equal(await gate(name, args, "deny"), "deny");
  assert.equal(await gate(name, {...args, path:"outside"}), "deny");
}
for (const name of ["bash","edit","web_fetch","plugin_manager","mcp__equity-lab__send",
                    "mcp__equity-desktop__stop","mcp__other__records"]) {
  assert.equal(await gate(name, {}), "deny");
}
assert.equal(await gate("skill", {name:"other"}), "deny");
assert.equal(await gate("skill", {name:"stock-analysis",path:"outside"}), "deny");
assert.equal(await gate("mcp__equity-lab__sample", {mode:"online",strategy_id:"a".repeat(64)}), "deny");
assert.equal(await gate("mcp__equity-lab__sample", {mode:"single",strategy_id:"../other"}), "deny");
"""
        completed = subprocess.run([shutil.which("node"), "--input-type=module", "-"],
                                   input=script, text=True, capture_output=True, cwd=ROOT,
                                   env={"PATH": os.defpath}, timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout, "")
        self.assertEqual(completed.stderr.strip(), "EAL_POLICY_READY_V1")
