"""Test Desktop setup with a synthetic DSH home and no subprocess or network access."""
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from scripts import setup_desktop as setup


class DesktopSetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = base / "项目 root"
        self.home = base / "dsh-home"
        self.profile = self.home / "profiles/desktop"
        self.profile.mkdir(parents=True)
        self.manifest = self.profile / setup.MANIFEST
        self.manifest.write_bytes(b'{"name":"dsh-profile-desktop","dsh":{"profile":{"bundles":["base"]}}}\n')
        self.lock = self.profile / setup.LOCK
        self.patch = self.profile / setup.PATCH
        self.link = self.profile / "node_modules" / setup.NAME
        self.plugin = self.root / "integrations/dsh/equity-presets"
        shutil.copytree(setup.ROOT / "integrations/dsh/equity-presets", self.plugin)
        self.mock(setup, "ROOT", self.root)
        self.mock(shutil, "which", return_value="/bin/dsh")
        self.probe = self.mock(setup, "_probe")
        self.desktop = self.mock(setup, "_desktop_running", return_value=True)

    def mock(self, module, attr, *args, **kwargs):
        patcher = patch.object(module, attr, *args, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def run_setup(self, *args, code=0):
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            status = setup.main(["--dsh-home", str(self.home), *args])
        self.assertEqual(status, code, output.getvalue())
        self.assertNotIn("PRIVATE_TEST_VALUE", output.getvalue())
        return output.getvalue()

    def legacy(self):
        # No duplicate copy of retired user prompts in the repository.
        rows = [{"id": f"preset-eal-{i}", "config": {"name": "专家", "id": f"eal-{i}"}} for i in range(6)]
        canonical = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        self.mock(setup, "LEGACY_HASH", hashlib.sha256(canonical.encode()).hexdigest())
        return "- insert:\r\n" + "".join("    - " + json.dumps(r) + "\r\n" for r in rows)

    def test_read_only_preview_then_fresh_install_is_repeatable(self):
        original = self.manifest.read_bytes()
        self.assertIn("data/reports", self.run_setup("--dry-run"))
        self.run_setup("--check", code=1)
        self.assertEqual(list(self.profile.iterdir()), [self.manifest])
        self.assertFalse((self.root / "data").exists())
        self.assertFalse((self.home / "backups").exists())
        self.probe.assert_not_called()
        self.run_setup()
        self.assertTrue(all((self.root / "data" / d).is_dir() for d in setup.DATA_DIRS))
        manifest = json.loads(self.manifest.read_bytes())
        self.assertEqual(manifest["dependencies"], {setup.NAME: "link:" + self.plugin.as_posix()})
        self.assertEqual(manifest["dsh"]["profile"]["bundles"], ["base", setup.NAME])
        self.assertEqual(self.link.resolve(), self.plugin)
        self.assertIn("version: link:" + os.path.relpath(self.plugin, self.profile), self.lock.read_text())
        self.assertFalse(self.patch.exists())
        self.run_setup("--check")
        self.run_setup()
        self.probe.assert_called_once()
        self.desktop.assert_not_called()
        backup, = (self.home / "backups").iterdir()
        self.assertEqual((backup / setup.MANIFEST).read_bytes(), original)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o700)
        self.assertEqual((backup / setup.MANIFEST).stat().st_mode & 0o777, 0o600)

    def test_preserves_other_plugins_user_patch_and_workspace_bytes(self):
        manifest = ('{"dependencies":{"other":"link:/other"},\r\n'
                    ' "dsh": {"profile":{"bundles": ["base", "other"], "model" : "PRIVATE_TEST_VALUE"}}}\r\n')
        other = ("      other:\n        specifier: link:/other\n        version: link:../../other\n")
        lock = setup.EMPTY_LOCK.replace("  .: {}\n", "  .:\n    dependencies:\n" + other) + "\npackages:\n  abc: {}\n"
        before = "- id: other\r\n  config: !!js PRIVATE_TEST_VALUE\r\n# keep\r\n"
        after = "\r\n- id: after\r\n"
        self.manifest.write_bytes(manifest.encode())
        self.lock.write_bytes(lock.encode())
        self.patch.write_bytes((before + self.legacy() + after).encode())
        saved = self.root / "data/strategies/custom.txt"
        saved.parent.mkdir(parents=True)
        saved.write_bytes(b"keep")
        self.run_setup()
        self.run_setup("--check")
        self.assertEqual(self.patch.read_bytes(), (before + after).encode())
        self.assertIn(b'"model" : "PRIVATE_TEST_VALUE"', self.manifest.read_bytes())
        self.assertIn(other, self.lock.read_text())
        self.assertTrue(self.lock.read_text().endswith("\npackages:\n  abc: {}\n"))
        self.assertEqual(saved.read_bytes(), b"keep")
        backup, = (self.home / "backups").iterdir()
        self.assertEqual((backup / setup.LOCK).read_bytes(), lock.encode())
        self.assertEqual((backup / setup.MANIFEST).read_bytes(), manifest.encode())
        self.assertIn(b"PRIVATE_TEST_VALUE", (backup / setup.PATCH).read_bytes())

    def test_exact_legacy_only_and_reject_custom_or_incomplete_patch(self):
        old = self.legacy()
        self.assertEqual(setup._migrate(old), "[]\r\n")
        for value in (old.replace("eal-2", "eal-other"), old + old, old.replace("    - {", "  - {"),
                      old + "    - id: extra", old.rsplit("    - ", 1)[0], "- id: equity-lab-presets",
                      old.replace('"config":', '"config": {}, "config":', 1)):
            with self.subTest(value=value):
                self.patch.write_bytes(value.encode())
                self.run_setup(code=2)
                self.assertEqual(self.patch.read_bytes(), value.encode())
        self.probe.assert_not_called()
        self.assertFalse((self.home / "backups").exists())

    def test_refuses_conflicts_and_existing_lock_without_modifying_anything(self):
        original = self.manifest.read_bytes()
        busy = self.profile / "package.json.lock"
        busy.write_text("123\n")
        self.run_setup(code=2)
        self.assertEqual(busy.read_text(), "123\n")
        busy.unlink()
        self.lock.write_text("lockfileVersion: '6.0'\n")
        self.run_setup(code=2)
        self.lock.unlink()
        self.link.parent.mkdir()
        self.link.symlink_to(self.root)
        self.run_setup(code=2)
        self.link.unlink()
        self.plugin.rename(self.root / "moved")
        self.plugin.symlink_to(self.root / "moved")
        self.run_setup(code=2)
        self.assertEqual(self.manifest.read_bytes(), original)
        self.assertFalse((self.home / "backups").exists())
        self.probe.assert_not_called()

    def test_running_desktop_protects_custom_home(self):
        original = self.manifest.read_bytes()
        with patch.dict(os.environ, {"DSH_HOME": str(self.home)}):
            self.assertIn("仍在运行", self.run_setup(code=2))
            self.desktop.side_effect = [False, True]
            self.assertIn("已启动", self.run_setup(code=2))
        self.assertEqual(self.manifest.read_bytes(), original)
        self.assertFalse(self.link.is_symlink())

    def test_no_profile_initialization_or_real_desktop_writes(self):
        with patch.object(Path, "home", return_value=self.home.parent):
            self.home.rename(self.home.parent / ".dsh")
            self.home = self.home.parent / ".dsh"
            self.run_setup("--dry-run")
            self.assertIn("仍在运行", self.run_setup(code=2))
        self.desktop.assert_called_once()
        (self.home / "profiles/desktop/package.json").unlink()
        self.assertIn("初始化", self.run_setup(code=2))
        self.probe.assert_not_called()

    def test_lock_replaced_during_probe_remains_with_its_new_owner(self):
        lock = self.profile / "package.json.lock"
        other = self.profile / "new-owner"
        other.write_text("456\n")
        self.probe.side_effect = lambda *_: other.replace(lock)
        self.run_setup(code=2)
        self.assertEqual(lock.read_text(), "456\n")
        self.assertFalse(self.link.exists())
        self.assertFalse((self.home / "backups").exists())

    def test_same_name_or_tampered_plugin_files_stop_before_changes(self):
        self.run_setup()
        self.probe.reset_mock()
        for target, old, new in [
            (self.manifest, "link:", "file:"),
            (self.lock, "version: link:", "version: file:"),
            (self.plugin / setup.MANIFEST, setup.NAME, "unknown"),
        ]:
            with self.subTest(target=target):
                original = target.read_bytes()
                modified = original.replace(old.encode(), new.encode())
                self.assertNotEqual(modified, original)
                target.write_bytes(modified)
                self.run_setup(code=2)
                self.assertEqual(target.read_bytes(), modified)
                target.write_bytes(original)
        self.probe.assert_not_called()

    def test_rollback_after_partial_write_and_on_probe_error(self):
        original = self.manifest.read_bytes()
        old = self.legacy().encode()
        self.patch.write_bytes(old)
        self.probe.side_effect = ValueError("失败")
        self.run_setup(code=2)
        self.assertFalse((self.home / "backups").exists())
        self.probe.side_effect = None
        write = setup._write

        def fail(path, text):
            if path == self.manifest:
                raise OSError("PRIVATE_TEST_VALUE")
            write(path, text)

        with patch.object(setup, "_write", side_effect=fail):
            self.run_setup(code=2)
        self.assertEqual(self.manifest.read_bytes(), original)
        self.assertEqual(self.patch.read_bytes(), old)
        self.assertFalse(self.lock.exists())
        self.assertFalse((self.root / "data").exists())
        self.assertFalse(self.link.parent.exists())
        self.assertFalse((self.profile / "package.json.lock").exists())
