import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.link_investing import SKILLS, link_skills


class SkillLinkTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name) / "project"
        self.target = self.project / ".dsh/skills"
        self.source = Path(temp.name) / "local"
        for name in SKILLS:
            path = self.source / name
            path.mkdir(parents=True)
            (path / "SKILL.md").write_text(f"---\nname: {name}\n---\n")

    def test_only_named_skills_are_linked_and_repeat_is_safe(self):
        (self.source / "other").mkdir()
        link_skills(self.source, self.project)
        link_skills(self.source, self.project)
        self.assertEqual({p.name for p in self.target.iterdir()}, set(SKILLS))
        for name in SKILLS:
            self.assertTrue((self.target / name).is_symlink())
            self.assertTrue((self.target / name).samefile(self.source / name))

    def test_missing_skill_and_conflict_are_checked_before_writing(self):
        conflict = self.target / SKILLS[-1]
        conflict.mkdir(parents=True)
        with self.assertRaises(ValueError):
            link_skills(self.source, self.project)
        self.assertEqual(list(self.target.iterdir()), [conflict])
        conflict.rmdir()
        (self.source / SKILLS[-1] / "SKILL.md").unlink()
        with self.assertRaises(ValueError):
            link_skills(self.source, self.project)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_reject_redirected_target(self):
        self.project.mkdir()
        self.target.parent.symlink_to(self.source, target_is_directory=True)
        with self.assertRaises(ValueError):
            link_skills(self.source, self.project)
        self.assertFalse((self.source / "skills").exists())
