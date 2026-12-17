"""Exercise the release CLI against isolated metadata, never the checkout."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import release


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        root = patch.object(release, "ROOT", self.root)
        root.start()
        self.addCleanup(root.stop)
        (self.root / "frontend").mkdir()
        self.original = {
            release.PROJECT: '[project]\r\nversion = "0.1.0" # 发布\r\n[tool.example]\r\nversion = "0.1.0"\r\n',
            release.PACKAGE: '{"other":{"version":"0.1.0"}, "version" : "0.1.0", "name":"示例"}\n',
            release.LOCK: '{"packages":{"node_modules/a":{"version":"0.1.0"},"":{"version":"0.1.0"}},'
                          '"version":"0.1.0"}\n',
            release.LOG: "# 更新日志\r\n\r\n## [Unreleased]\r\n\r\n### 新增\r\n\r\n- 样例功能\r\n",
        }
        for name, source in self.original.items():
            (self.root / name).write_bytes(source.encode())

    def cli(self, *args, error=False):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            if error:
                with self.assertRaises(SystemExit) as result:
                    release.main(args)
                self.assertNotEqual(result.exception.code, 0)
                return stderr.getvalue()
            release.main(args)
        return stdout.getvalue()

    def files(self):
        return {name: (self.root / name).read_bytes().decode() for name in self.original}

    def test_check_and_preview_are_read_only_and_notes_need_a_release(self):
        self.assertIn("0.1.0", self.cli("check"))
        self.cli("notes", error=True)
        self.assertIn("样例功能", self.cli("prepare", "0.2.0"))
        for flag in ("--a", "--ap", "--app", "--appl"):
            self.cli("prepare", "0.2.0", flag, error=True)
        self.assertEqual(self.files(), self.original)
        self.assertFalse((self.root / "tmp").exists())

    def test_apply_preserves_format_and_dependencies_then_only_prints_current_notes(self):
        self.cli("prepare", "0.10.0", "--apply")
        latest = self.files()
        self.assertEqual(latest[release.PROJECT], self.original[release.PROJECT].replace("0.1.0", "0.10.0", 1))
        self.assertEqual(latest[release.PACKAGE],
                         self.original[release.PACKAGE].replace('"version" : "0.1.0"', '"version" : "0.10.0"'))
        lock = json.loads(latest[release.LOCK])
        self.assertEqual(lock["version"], "0.10.0")
        self.assertEqual(lock["packages"][""]["version"], "0.10.0")
        self.assertEqual(lock["packages"]["node_modules/a"]["version"], "0.1.0")
        self.assertEqual(latest[release.LOG], self.original[release.LOG].replace(
            "## [Unreleased]", f"## [Unreleased]\r\n\r\n## [0.10.0] - {date.today().isoformat()}"))
        self.cli("check")
        self.assertEqual(self.cli("notes"), "### 新增\r\n\r\n- 样例功能\n")
        self.cli("prepare", "0.11.0", "--apply", error=True)
        self.assertEqual(self.files(), latest)
        (self.root / release.LOG).write_bytes(latest[release.LOG].replace(
            "[Unreleased]", "[Unreleased]\r\n\r\n- 第二项").encode())
        self.cli("prepare", "1.0.0", "--apply")
        self.assertEqual(self.cli("notes"), "- 第二项\n")
        self.assertIn("样例功能", self.files()[release.LOG])

    def test_rejects_invalid_or_stale_versions_and_conflicting_manifests(self):
        for version in ("0.1.0", "0.0.9", "0.1", "0.01.1", "v1.0.0", "1.0.0-rc.1", "1.0.0+build"):
            self.cli("prepare", version, "--apply", error=True)
        self.assertEqual(self.files(), self.original)
        for name, value in (
            (release.PROJECT, '[project]\nversion="0.1.0"\nversion="0.2.0"\n'),
            (release.PROJECT, '[tool.x]\nversion="0.1.0"\n'),
            (release.PACKAGE, '{"version":"0.1.0","version":"0.1.0"}'),
            (release.PACKAGE, '{"version":"0.2.1"}'),
            (release.LOCK, '{"version":"0.1.0","packages":{"":{"version":"0.1.2"}}}'),
            (release.LOCK, '{"version":"0.1.2","packages":{"":{"version":"0.1.0"}}}'),
            (release.LOCK, '{"version":"0.1.0"}'),
        ):
            with self.subTest(name=name, value=value):
                path = self.root / name
                path.write_text(value)
                self.cli("check", error=True)
                self.cli("prepare", "0.2.0", "--apply", error=True)
                self.assertEqual(self.files(), dict(self.original, **{name: value}))
                path.write_bytes(self.original[name].encode())

    def test_missing_notes_duplicates_dates_and_release_order(self):
        path = self.root / release.LOG
        header = "## [Unreleased]\n"
        old = "## [0.1.0] - 2025-02-28\n- 初始版本\n"
        for invalid in (old, header + header, header + old + old, header + "## [0.1.0]\n",
                        header + old.replace("02-28", "02-29"), header + old.replace("0.1.0", "0.2.0"),
                        header + old + "## [0.0.1] - 2025-03-01\n- 错误顺序\n"):
            path.write_text(invalid)
            self.cli("check", error=True)
        path.write_text(header + "### 预留\n<!-- 待写 -->\n" + old)
        self.cli("check")
        self.cli("prepare", "0.2.0", "--apply", error=True)

    def test_symlinked_manifest_directory_and_scratch_are_rejected(self):
        for name in (release.PROJECT, "frontend", release.LOG):
            path = self.root / name
            moved = path.rename(self.root / "elsewhere")
            path.symlink_to(moved)
            self.cli("prepare", "0.2.0", "--apply", error=True)
            path.unlink()
            moved.rename(path)
        (self.root / "tmp").symlink_to(self.root / "frontend")
        self.cli("prepare", "0.2.0", "--apply", error=True)
        self.assertEqual(self.files(), self.original)

    def test_concurrent_edits_abort_and_write_failure_rolls_back(self):
        original_read = release._read
        count = 0

        def edit(root):
            nonlocal count
            count += 1
            if count == 3:  # After the first replacement but before the others.
                (root / release.LOG).write_text("人工修改")
            return original_read(root)

        with patch.object(release, "_read", edit):
            self.cli("prepare", "0.2.0", "--apply", error=True)
        self.assertEqual(self.files(), {**self.original, release.LOG: "人工修改"})
        (self.root / release.LOG).write_bytes(self.original[release.LOG].encode())
        replace = os.replace

        def fail(src, dest):
            if dest == self.root / release.LOCK:
                raise OSError("模拟写入失败")
            replace(src, dest)

        with patch.object(release.os, "replace", fail):
            self.cli("prepare", "0.2.0", "--apply", error=True)
        self.assertEqual(self.files(), self.original)
        self.assertEqual(list((self.root / "tmp").iterdir()), [])

    def test_partial_rollback_preserves_concurrent_changes_and_recovers_other_files(self):
        replace = os.replace
        package = self.root / release.PACKAGE
        moved = self.root / "moved.json"

        def interfere(src, dest):
            if dest == package and src.name.startswith("new"):
                replace(src, dest)
                if case == "move":
                    dest.rename(moved)
                elif case == "edit":
                    dest.write_text("人工修改")
            elif case == "denied" and dest in (package, self.root / release.LOCK):
                raise PermissionError("模拟写入和回退失败")
            else:
                replace(src, dest)

        for case in ("move", "edit", "denied"):
            with self.subTest(case=case), patch.object(release.os, "replace", interfere):
                for name, content in self.original.items():
                    (self.root / name).write_bytes(content.encode())
                error = self.cli("prepare", "0.2.0", "--apply", error=True)
                self.assertIn(release.PACKAGE, error)
                self.assertIn("请检查", error)
                for name in (release.PROJECT, release.LOCK, release.LOG):
                    self.assertEqual((self.root / name).read_bytes(), self.original[name].encode())
                if case == "move":
                    self.assertFalse(package.exists())
                    self.assertEqual(json.loads(moved.read_text())["version"], "0.2.0")
                elif case == "edit":
                    self.assertEqual(package.read_text(), "人工修改")
                else:
                    self.assertEqual(json.loads(package.read_text())["version"], "0.2.0")
