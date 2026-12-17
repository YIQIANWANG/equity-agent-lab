"""Validate project-controlled DSH definitions and isolated role composition."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from equity_agent_lab.workbench import agents, preset


class AgentCatalogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "agents"
        shutil.copytree(agents.ROOT / "agents", self.folder)
        self.path = self.folder / "valuation/preset.yml"
        self.config = json.loads(self.path.read_text())

    def test_all_roles_have_unique_prompts_ids_and_explicit_tools(self):
        roles = agents.catalog(self.root)
        self.assertEqual(set(roles), {"equity-research", "investment-assistant", "strategy-research",
                                      "financial-analysis", "industry-research", "valuation", "risk-review"})
        self.assertEqual(set(roles[agents.DEFAULT_AGENT]["children"]), set(roles) - {agents.DEFAULT_AGENT})
        self.assertEqual(set(roles[agents.DEFAULT_AGENT]["tools"]), set(agents.TOOLS))
        self.assertNotIn("stock_backtest", roles["valuation"]["tools"])
        self.assertNotIn("records", roles["financial-analysis"]["tools"])
        self.assertEqual(len({role["prompt"] for role in roles.values()}), len(roles))
        for name, role in roles.items():
            with self.subTest(name=name):
                rows = json.loads(preset.build_patch(agents.ROOT, agent_id=name))
                host = {r["id"]: r for r in rows if "id" in r}
                presets = {p["id"]: p["config"] for row in rows for p in row.get("insert", [])}
                selected = host["agent-preset-registry"]["config"]["default"]
                self.assertEqual(selected, "eal-" + name)
                config = presets["preset-" + selected]
                self.assertEqual(config["id"], selected)
                plugins = {p["id"]: p.get("config") for p in config["plugins"]}
                self.assertIn(role["prompt"], plugins["persona"]["prefix"])
                self.assertEqual(presets["equity-research-policy"]["tools"], role["tools"])

    def test_no_fallback_or_research_context_in_isolation(self):
        for agent_id in ("", "missing", "../../outside", [], False):
            with self.subTest(agent_id=agent_id), self.assertRaises(ValueError):
                preset.build_patch(agents.ROOT, agent_id=agent_id)
        for isolated in (dict(probe=True), dict(review_sha256="f" * 64)):
            with self.assertRaises(ValueError):
                preset.build_patch(agents.ROOT, agent_id=agents.DEFAULT_AGENT, **isolated)

    def test_reject_invalid_names_capabilities_and_graph(self):
        for changes in (dict(id="industry-research"), dict(label="投研助手"), dict(label=" "),
                        dict(prompt="/outside"), dict(tools=["shell"]), dict(tools=[]),
                        dict(tools=["records", "records"]), dict(tools=[["nested"]]),
                        dict(children="risk-review"), dict(children=["missing"]),
                        dict(children=["valuation"]), dict(children=[agents.DEFAULT_AGENT]),
                        dict(children=["risk-review"]), dict(children=["financial-analysis"] * 2)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.path.write_text(json.dumps({**self.config, **changes}))
                agents.catalog(self.root)
        for text in ('{}', '[]', '!!js bad', '{"label":"bad",' + json.dumps(self.config)[1:]):
            self.path.write_text(text)
            with self.assertRaises(ValueError):
                agents.catalog(self.root)

    def test_reject_missing_blank_large_linked_or_redirected_content(self):
        prompt = self.path.parent / "prompt.md"
        for path in (prompt, self.path, self.path.parent, self.folder):
            with self.subTest(path=path):
                target = self.root / "outside"
                path.rename(target)
                path.symlink_to(target, target_is_directory=target.is_dir())
                with self.assertRaises(ValueError):
                    agents.catalog(self.root)
                path.unlink()
                target.rename(path)
        for content in ("", "\t", "a\x00b", "a" * 16385):
            prompt.write_text(content)
            with self.assertRaises(ValueError):
                agents.catalog(self.root)
        prompt.unlink()
        with self.assertRaises(ValueError):
            agents.catalog(self.root)
