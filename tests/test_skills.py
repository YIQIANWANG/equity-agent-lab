import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from equity_agent_lab.workbench.preset import SKILLS, company_methods, validate_skills


class ProjectSkillTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        self.skills = self.root / ".agents/skills"
        for name in SKILLS:
            path = self.skills / name
            path.mkdir(parents=True)
            (path / "SKILL.md").write_text(f"---\nname: {name}\ndescription: fixture\n---\nHello")

    def test_checkout_has_eight_independent_skills(self):
        root = Path(__file__).resolve().parents[1]
        directory = validate_skills(root)
        self.assertEqual(len(set(SKILLS)), 8)
        self.assertEqual({p.parent.name for p in directory.rglob("SKILL.md")}, set(SKILLS))
        self.assertEqual(validate_skills(self.root), self.skills)

    def test_company_uses_only_the_four_bounded_method_notes(self):
        methods = company_methods(Path(__file__).resolve().parents[1])
        self.assertEqual(set(methods), {"stock-analysis", "investing-company-research",
                                       "investing-market-data", "investing-valuation"})
        self.assertLess(sum(map(len, methods.values())), 500)
        self.assertNotIn("scripts/", str(methods))
        self.assertFalse(company_methods(self.root))

    def test_reject_unlisted_entries_and_missing_skills(self):
        for name in ("other.md", "other", "stock-analysis/nested/SKILL.md"):
            with self.subTest(name=name):
                item = self.skills / name
                if item.suffix:
                    item.parent.mkdir(exist_ok=True)
                    item.touch()
                else:
                    item.mkdir()
                with self.assertRaises(ValueError):
                    validate_skills(self.root)
                if item.is_file():
                    item.unlink()
                else:
                    item.rmdir()
        (self.skills / "investing-valuation/SKILL.md").unlink()
        with self.assertRaises(ValueError):
            validate_skills(self.root)

    def test_reject_misnamed_or_empty_skill(self):
        name = "investing-market-data"
        entry = self.skills / name / "SKILL.md"
        for fields, body in (("name: other", "ok"), (f"name: {name}\nname: other skill", "ok"),
                             (f"name: {name}", "  ")):
            with self.subTest(fields=fields, body=body):
                entry.write_text(f"---\n{fields}\ndescription: fixture\n---\n{body}")
                with self.assertRaises(ValueError):
                    validate_skills(self.root)

    def test_reject_redirected_skills_and_resources(self):
        resource = self.skills / "stock-analysis/references"
        resource.mkdir()
        for item in (self.skills.parent, self.skills, self.skills / "investing-options",
                     self.skills / "strategy-research/SKILL.md", resource):
            with self.subTest(path=item.relative_to(self.root)):
                outside = self.root.parent / "elsewhere"
                item.rename(outside)
                item.symlink_to(outside, target_is_directory=outside.is_dir())
                with self.assertRaises(ValueError):
                    validate_skills(self.root)
                item.unlink()
                outside.rename(item)
