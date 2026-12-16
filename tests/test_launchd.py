"""All service control is mocked. Even the simulated user's home is temporary."""

import os
import plistlib
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from equity_agent_lab.periodic.launchd import schedule


class LaunchdTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(temp.name)
        self.home = Path.cwd() / "home"
        self.home.mkdir()
        self.job = Path("研究 1; $(ignored).json")
        self.job.write_text("PRIVATE", encoding="utf-8")
        self.loaded = False
        self.fail_command = None
        self.timeout = False
        self.output = ""
        for target, name, value in (
            (Path, "home", lambda: self.home), (sys, "platform", "darwin"), (os, "getuid", lambda: 501),
            (subprocess, "run", self.launchctl),
        ):
            guard = patch.object(target, name, value, create=True)
            guard.start()
            self.addCleanup(guard.stop)
        self.calls = []
        self.preview = schedule("preview", self.job, at="09:07")
        self.path = Path(self.preview["path"])
        self.assertEqual(self.path.parent, self.home / "Library/LaunchAgents")

    def launchctl(self, args, **options):
        self.assertEqual(args[0], "/bin/launchctl")
        self.assertFalse(options.get("shell"))
        self.assertEqual(options["stdout"], subprocess.PIPE if args[1] == "print" else subprocess.DEVNULL)
        self.assertEqual(options["stderr"], subprocess.DEVNULL)
        self.assertGreater(options["timeout"], 0)
        command = args[1]
        self.calls.append(command)
        if command == "print":
            self.assertEqual(args[2:], [f"gui/501/{self.preview['label']}"])
        else:
            self.assertEqual(args[2:], ["gui/501", str(self.path)])
            self.assertTrue(self.path.is_file())
        if self.fail_command == command:
            return subprocess.CompletedProcess(args, 5, stderr="PRIVATE")
        if command == "print":
            return subprocess.CompletedProcess(args, 0 if self.loaded else 113, stdout=self.output)
        self.assertIn(command, ("bootstrap", "bootout"))
        self.loaded = command == "bootstrap"
        if self.timeout:
            raise subprocess.TimeoutExpired(args, timeout=15)
        return subprocess.CompletedProcess(args, 0)

    def test_preview_uses_argv_calendar_and_stable_identity_only(self):
        with patch.object(sys, "platform", "linux"):
            weekly = schedule("preview", self.job.absolute(), at="23:59", weekday=7, save=True)
            with self.assertRaises(ValueError):
                schedule("enable", self.job, at="09:07")
        daily, spec = self.preview["plist"], weekly["plist"]
        self.assertEqual(spec["Label"], daily["Label"])
        self.assertEqual(weekly["path"], self.preview["path"])
        self.assertEqual(spec["WorkingDirectory"], str(Path.cwd()))
        self.assertNotIn("RunAtLoad", spec)
        self.assertNotIn("KeepAlive", spec)
        self.assertEqual((spec["StandardOutPath"], spec["StandardErrorPath"]), ("/dev/null", "/dev/null"))
        self.assertEqual(spec["StartCalendarInterval"], {"Hour": 23, "Minute": 59, "Weekday": 7})
        self.assertEqual(daily["StartCalendarInterval"], {"Hour": 9, "Minute": 7})
        args = [os.path.abspath(sys.executable), "-B", "-m", "equity_agent_lab", "run", "--job",
                str(self.job.absolute())]
        self.assertEqual(daily["ProgramArguments"], args)
        self.assertEqual(spec["ProgramArguments"], [*args, "--save"])
        self.assertNotIn("PRIVATE", plistlib.dumps(spec).decode())
        other = Path("other.json")
        other.touch()
        self.assertNotEqual(schedule("preview", other, at="09:07")["label"], daily["Label"])
        self.assertFalse(self.calls)
        self.assertFalse(list(self.home.iterdir()))

    def test_reject_invalid_flags_before_service_control(self):
        for clock in (None, "9:30", "24:00", "12:60", "00:00:00", True):
            with self.assertRaises(ValueError):
                schedule("enable", self.job, at=clock)
        for weekday in (0, 8, 1.2, "2", True):
            with self.assertRaises(ValueError):
                schedule("enable", self.job, at="00:00", weekday=weekday)
        for action in ("status", "disable", "unknown"):
            with self.assertRaises(ValueError):
                schedule(action, self.job, at="00:00")
        self.assertEqual(self.calls, [])

    def test_install_stages_in_project_tmp_only_and_cleans_it(self):
        link = os.link
        root = Path.cwd() / "tmp"

        def publish(source, target):
            self.assertEqual(Path(source).parent.parent, root)
            self.assertEqual(target, self.path)
            return link(source, target)

        with patch.object(os, "link", side_effect=publish) as publish_call:
            schedule("enable", self.job, at="09:07")
        publish_call.assert_called_once()
        self.assertEqual(list(root.iterdir()), [])
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_idempotent_enable_status_and_disable_after_job_deleted(self):
        self.assertFalse(schedule("status", self.job)["installed"])
        for changed in (True, False):
            result = schedule("enable", self.job, at="09:07", weekday=1, save=True)
            self.assertEqual(result["changed"], changed)
            self.assertTrue(result["installed"] and result["loaded"])
            self.assertEqual(plistlib.loads(self.path.read_bytes()), result["plist"])
            self.assertEqual(self.path.stat().st_mode & 0o077, 0)
        original = self.path.read_bytes()
        with self.assertRaises(ValueError):
            schedule("enable", self.job, at="09:07", weekday=1)
        self.assertEqual(self.path.read_bytes(), original)
        self.job.unlink()
        self.assertTrue(schedule("status", self.job)["loaded"])
        for changed in (True, False):
            result = schedule("disable", self.job)
            self.assertEqual(result["changed"], changed)
            self.assertFalse(result["installed"] or result["loaded"])
        self.assertEqual(self.calls.count("bootstrap"), 1)
        self.assertEqual(self.calls.count("bootout"), 1)

    def test_failed_bootstrap_only_rolls_back_its_new_file(self):
        self.fail_command = "bootstrap"
        with self.assertRaisesRegex(ValueError, "bootstrap") as error:
            schedule("enable", self.job, at="09:07")
        self.assertNotIn("PRIVATE", str(error.exception))
        self.assertEqual(list(self.path.parent.iterdir()), [])
        original = plistlib.dumps(self.preview["plist"])
        self.path.write_bytes(original)
        with self.assertRaises(ValueError):
            schedule("enable", self.job, at="09:07")
        self.assertEqual(self.path.read_bytes(), original)
        self.fail_command = None
        self.assertTrue(schedule("enable", self.job, at="09:07")["loaded"])
        status = schedule("status", self.job)
        self.assertEqual((status["at"], status["weekday"], status["save"]), ("09:07", None, False))
        self.assertIsNone(status["last_exit_code"])
        self.fail_command = "bootout"
        with self.assertRaises(ValueError):
            schedule("disable", self.job)
        self.assertEqual(self.path.read_bytes(), original)

    def test_status_uses_installed_schedule_and_only_exposes_numeric_exit_code(self):
        keys = ("at", "weekday", "save", "last_exit_code")
        status = schedule("status", self.job)
        self.assertTrue(all(status[k] is None for k in keys))
        schedule("enable", self.job, at="00:08", weekday=7, save=True)
        self.job.unlink()
        raw = self.path.read_bytes()
        self.calls.clear()
        for field, expected in (("0", 0), ("2", 2), ("-5", -5), ("(never exited)", None),
                                ("PRIVATE", None), ("2\nlast exit code = 3", None)):
            self.output = f"environment = PRIVATE\n\tlast exit code = {field}\n"
            status = schedule("status", self.job)
            self.assertTrue(status["loaded"])
            self.assertFalse(status["changed"])
            self.assertEqual(tuple(status[k] for k in keys), ("00:08", 7, True, expected))
            self.assertNotIn("PRIVATE", str(status))
        self.loaded = False
        self.output = "last exit code = 1"
        status = schedule("status", self.job)
        self.assertFalse(status["loaded"])
        self.assertEqual(tuple(status[k] for k in keys), ("00:08", 7, True, None))
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(set(self.calls), {"print"})

    def test_print_failure_or_loaded_service_without_our_file_cannot_mutate(self):
        self.fail_command = "print"
        with self.assertRaises(ValueError):
            schedule("enable", self.job, at="09:07")
        self.fail_command, self.loaded = None, True
        with self.assertRaises(ValueError):
            schedule("enable", self.job, at="09:07")
        with self.assertRaises(ValueError):
            schedule("disable", self.job)
        self.assertFalse(self.path.exists())
        self.assertEqual(set(self.calls), {"print"})

    def test_timeout_after_registration_preserves_control_file(self):
        self.timeout = True
        with self.assertRaisesRegex(ValueError, "bootstrap"):
            schedule("enable", self.job, at="09:07")
        self.timeout = False
        self.assertTrue(schedule("status", self.job)["loaded"])
        self.assertTrue(schedule("disable", self.job)["changed"])
        self.assertFalse(self.path.exists())

    def test_foreign_files_and_symlinks_are_never_replaced_or_removed(self):
        self.path.parent.mkdir(parents=True)
        for raw in (b"PRIVATE", plistlib.dumps(dict(self.preview["plist"], RunAtLoad=True))):
            self.path.write_bytes(raw)
            with self.assertRaises(ValueError):
                schedule("enable", self.job, at="09:07")
            with self.assertRaises(ValueError):
                schedule("disable", self.job)
            self.assertEqual(self.path.read_bytes(), raw)
        self.path.unlink()
        self.path.symlink_to(self.job.absolute())
        with self.assertRaises(ValueError):
            schedule("disable", self.job)
        self.assertTrue(self.path.is_symlink())
        self.path.unlink()
        self.path.parent.rmdir()
        self.path.parent.symlink_to(Path.cwd(), target_is_directory=True)
        with self.assertRaises(ValueError):
            schedule("enable", self.job, at="09:07")
        self.assertEqual(self.job.read_text(encoding="utf-8"), "PRIVATE")
        self.assertFalse(self.calls)
