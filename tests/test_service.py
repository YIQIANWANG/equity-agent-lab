"""No real launchctl, listeners, model, user profile, or network in these tests."""
import fcntl
import io
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

from equity_agent_lab.workbench import service


class WorkbenchServiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        self.root = Path.cwd()
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin = self.root / ".venv/bin"
        self.bin.mkdir(parents=True)
        for name in ("dsh", "node", "python"):
            binary = self.bin / name
            binary.touch(mode=0o700)
        for guard in (
            patch.object(Path, "home", return_value=self.home),
            patch.object(sys, "platform", "darwin"),
            patch.object(service, "ROOT", self.root),
            patch.dict(os.environ, {"PATH": str(self.bin), "API_KEY": "private-example"}, clear=True),
            patch.object(subprocess, "run", self.run_stub),
            patch.object(service.time, "sleep"),
        ):
            guard.start()
            self.addCleanup(guard.stop)
        self.unit = service._Service()
        self.commands = []
        self.source = None
        self.pid = "123"
        self.owner = None
        self.inject = None
        self.fault = None

    def run_stub(self, args, **options):
        self.assertFalse(options.get("shell"))
        self.assertGreater(options["timeout"], 0)
        if args[0] == "/usr/sbin/lsof":
            self.assertIn("-iTCP:8765", args)
            if self.fault == "listeners":
                raise subprocess.TimeoutExpired(args, 3, output=b"private-example")
            return subprocess.CompletedProcess(args, 0 if self.owner else 1, self.owner or "", "")
        self.assertEqual(args[0], "/bin/launchctl")
        self.assertEqual(options["stderr"], subprocess.DEVNULL)
        command = args[1]
        if self.fault == command:
            return subprocess.CompletedProcess(args, 5, "private-example", "private-example")
        if command == "print":
            self.assertEqual(args[2:], [self.unit.target])
            if not self.source:
                return subprocess.CompletedProcess(args, 113)
            lines = "\n".join("\t\t" + arg for arg in self.unit.args)
            output = (f"{self.unit.target} = {{\n\tpath = {self.source}\n"
                      f"\tprogram = {self.unit.python}\n\targuments = {{\n{lines}\n\t}}\n"
                      "\tenvironment = {\n\t\tCREDENTIAL => private-example\n\t}\n")
            if self.pid:
                output += f"\tpid = {self.pid}\n"
            if self.inject:
                output = self.inject(output)
            return subprocess.CompletedProcess(args, 0, output + "}\n")
        self.commands.append(command)
        if command == "bootstrap":
            self.assertEqual(args[2:], [self.unit.domain, str(self.unit.local)])
            self.assertTrue(self.unit.local.is_file())
            self.source = self.unit.local
            if self.fault != "startup":
                self.owner = self.pid
        else:
            self.assertEqual(command, "bootout")
            self.assertEqual(args[2:], [self.unit.target])
            self.source = self.owner = None
        if self.fault == "timeout":
            raise subprocess.TimeoutExpired(args, 15)
        return subprocess.CompletedProcess(args, 0)

    def test_managed_lifecycle_and_login_are_independent(self):
        self.assertEqual(service.service_status()["state"], "stopped")
        self.assertFalse((self.root / "data").exists())
        self.assertEqual(service.control("start")["state"], "running")
        self.assertFalse(service.control("start")["autostart"])
        self.assertTrue(service.control("enable")["autostart"])
        self.assertTrue(service.control("enable")["autostart"])
        self.assertEqual(self.commands, ["bootstrap"])
        self.assertEqual(service.control("restart")["state"], "running")
        self.assertTrue(service.control("stop")["autostart"])
        self.assertFalse(service.control("stop")["managed"])
        self.assertEqual(self.commands, ["bootstrap", "bootout", "bootstrap", "bootout"])
        # Simulate login launching the installed copy, not the transient job.
        self.source, self.owner = self.unit.login, self.pid
        self.assertEqual(service.control("disable")["state"], "running")
        self.assertFalse(service.control("disable")["autostart"])
        self.assertFalse(self.unit.login.exists())
        self.assertEqual(service.control("stop")["state"], "stopped")

    def test_config_contains_no_secrets_or_shell_and_uses_fixed_venv(self):
        service.control("enable")
        self.assertFalse(self.commands)
        raw = self.unit.login.read_bytes()
        self.assertEqual(raw, self.unit.local.read_bytes())
        job = plistlib.loads(raw)
        self.assertEqual(job["WorkingDirectory"], str(self.root))
        self.assertEqual(job["ProgramArguments"], [str(self.bin / "python"), "-B", "-E", "-s", "-m",
                                                  "equity_agent_lab.workbench.service", "_serve"])
        self.assertTrue(job["RunAtLoad"])
        self.assertNotIn("KeepAlive", job)
        self.assertNotIn("EnvironmentVariables", job)
        self.assertEqual((job["StandardOutPath"], job["StandardErrorPath"]), ("/dev/null", "/dev/null"))
        for path in (self.unit.local, self.unit.login, self.unit.route):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn(b"private-example", path.read_bytes())
        service.control("start")
        with patch.object(sys, "argv", ["service", "status"]), redirect_stdout(io.StringIO()) as out:
            service.main()
        text = out.getvalue()
        self.assertEqual(set(json.loads(text)), {"state", "detail", "managed", "autostart"})
        self.assertNotIn("private-example", text)
        self.assertNotIn(str(self.root), text)

    def test_explicit_route_survives_clean_launch_environment(self):
        try:
            import_module("equity_agent_lab.workbench.models")
        except ImportError:
            self.skipTest("独立模型需要安装工作台依赖")
        directory = self.home / "independent"
        directory.mkdir()
        config = {"EAL_DSH_ENABLED": "1", "EAL_DSH_PROVIDER": "fixture", "EAL_DSH_MODEL": "demo",
                  "EAL_DSH_HOME": str(directory)}
        with patch.dict(os.environ, dict(config, EAL_DSH_MODEL="sk-fake")), self.assertRaises(ValueError):
            service.control("enable")
        self.assertFalse(self.unit.route.exists())
        with patch.dict(os.environ, config):
            service.control("enable")
        self.assertNotIn(b"fixture", self.unit.login.read_bytes())
        with patch.object(os, "execve") as start:
            self.unit.serve()
        executable, argv, env = start.call_args.args
        self.assertEqual(argv, [str(self.bin / "python"), "-B", "-m", "equity_agent_lab.workbench"])
        self.assertEqual(executable, argv[0])
        self.assertNotIn("API_KEY", env)
        self.assertEqual({k: env[k] for k in config}, config)
        self.assertEqual(env["EAL_DSH_BIN"], str(self.bin / "dsh"))
        service.control("start")
        with patch.dict(os.environ, EAL_DSH_ENABLED="0"), self.assertRaises(ValueError):
            service.control("restart")
        self.assertEqual(self.commands, ["bootstrap"])
        self.unit.route.unlink()
        with self.assertRaises(ValueError):
            service.control("restart")
        self.assertEqual(self.commands, ["bootstrap"])

    def test_retired_flag_is_ignored_without_rewriting_legacy_routes(self):
        with patch.dict(os.environ, EAL_DESKTOP_ENABLED="1"):
            service.control("enable")
        route = service._route(self.unit.route)
        self.assertNotIn("EAL_DESKTOP_ENABLED", route)
        for value in ("0", "1"):
            previous = service._encode(dict(route, EAL_DESKTOP_ENABLED=value))
            self.unit.route.write_bytes(previous)
            with patch.object(os, "execve") as start:
                self.unit.serve()
            self.assertNotIn("EAL_DESKTOP_ENABLED", start.call_args.args[2])
            self.assertEqual(self.unit.route.read_bytes(), previous)
        self.unit.route.write_bytes(service._encode(dict(route, EAL_DESKTOP_ENABLED="invalid")))
        with self.assertRaises(ValueError):
            service._route(self.unit.route)

    def test_incomplete_routes_and_unknown_environment_are_rejected(self):
        for config in ({"EAL_DSH_ENABLED": "1"}, {"EAL_DSH_ENABLED": "other"},
                       {"EAL_DSH_MODEL": "demo"}, {"EAL_DSH_PATCH": "forbidden"},
                       {"EAL_DSH_BIN": "/not/a/command"}):
            with self.subTest(config=config), patch.dict(os.environ, config), self.assertRaises(ValueError):
                service.control("enable")
        self.assertFalse(self.unit.login.exists())
        self.assertFalse(self.unit.route.exists())
        with patch.dict(os.environ, EAL_DSH_ENABLED="0"):
            service.control("enable")
        with patch.object(os, "execve") as call:
            self.unit.serve()
            self.assertEqual(call.call_args.args[2]["EAL_DSH_ENABLED"], "0")
        raw = json.loads(self.unit.route.read_bytes())
        raw["route"]["EXTRA_ENV"] = "private-example"
        self.unit.route.write_text(json.dumps(raw))
        with self.assertRaises(ValueError):
            service.control("start")
        self.assertFalse(self.commands)

    def test_external_process_never_taken_over(self):
        self.owner = "9000"
        self.assertEqual(service.service_status()["state"], "external")
        for action in ("start", "restart", "stop", "configure"):
            with self.assertRaises(service.Conflict):
                service.control(action)
        self.assertFalse(self.commands)
        self.assertFalse(self.unit.local.exists())

    def test_missing_route_never_becomes_desktop_after_stop(self):
        with patch.dict(os.environ, EAL_DSH_ENABLED="0"):
            service.control("start")
        service.control("stop")
        self.unit.route.unlink()
        for action in ("start", "restart", "enable"):
            with self.assertRaisesRegex(ValueError, "configure"):
                service.control(action)
            self.assertFalse(self.unit.route.exists())
        self.assertEqual(self.commands, ["bootstrap", "bootout"])
        with patch.dict(os.environ, EAL_DSH_ENABLED="0"):
            service.control("configure")
        self.assertEqual(service.control("start")["state"], "running")
        self.assertEqual(json.loads(self.unit.route.read_bytes())["mode"], "0")

    def test_restart_waits_for_previous_lifespan_lock_after_bootout(self):
        service.control("start")
        with (self.root / "data/server.lock").open("a") as previous:
            fcntl.flock(previous, fcntl.LOCK_EX | fcntl.LOCK_NB)

            def drain(_):
                self.assertEqual(self.commands, ["bootstrap", "bootout"])
                self.assertIsNone(self.owner)
                fcntl.flock(previous, fcntl.LOCK_UN)

            service.time.sleep.side_effect = drain
            self.assertEqual(service.control("restart")["state"], "running")
            service.time.sleep.assert_called_once()
            self.assertEqual(self.commands, ["bootstrap", "bootout", "bootstrap"])

    def test_busy_or_linked_lifespan_lock_never_bootstraps(self):
        service.control("start")
        lock = self.root / "data/server.lock"
        with lock.open("a") as previous:
            fcntl.flock(previous, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(ValueError):
                service.control("restart")
            with self.assertRaises(service.Conflict):
                service.control("start")
        lock.unlink()
        lock.symlink_to(self.unit.local)
        with self.assertRaises(service.Conflict):
            service.control("start")
        self.assertEqual(self.commands, ["bootstrap", "bootout"])

    def test_reconfigure_requires_inactive_service_and_trusted_configuration(self):
        service.control("start")
        original = self.unit.route.read_bytes()
        with self.assertRaises(service.Conflict):
            service.control("configure")
        service.control("stop")
        service.control("enable")
        with self.assertRaises(service.Conflict):
            service.control("configure")
        service.control("disable")
        with patch.dict(os.environ, EAL_DSH_ENABLED="1"), self.assertRaises(ValueError):
            service.control("configure")
        self.assertEqual(original, self.unit.route.read_bytes())
        with patch.dict(os.environ, EAL_DSH_ENABLED="0"):
            self.assertEqual(service.control("configure")["state"], "stopped")
        self.assertEqual(json.loads(self.unit.route.read_bytes())["mode"], "0")
        self.assertEqual(self.unit.route.stat().st_mode & 0o777, 0o600)
        self.unit.route.write_bytes(b'{"format":"other"}')
        with self.assertRaises(ValueError):
            service.control("configure")
        self.assertEqual(self.unit.route.read_bytes(), b'{"format":"other"}')
        self.unit.route.unlink()
        self.unit.route.symlink_to(self.unit.local)
        with self.assertRaises(service.Conflict):
            service.control("configure")
        self.assertTrue(self.unit.route.is_symlink())
        self.assertEqual(self.commands, ["bootstrap", "bootout"])

    def test_offline_reconfigure_after_dsh_binary_moved(self):
        service.control("configure")
        original = self.unit.route.read_bytes()
        moved = (self.bin / "dsh").rename(self.bin / "dsh-v2")
        with patch.dict(os.environ, EAL_DSH_BIN=str(self.bin / "missing")), self.assertRaises(ValueError):
            service.control("configure")
        with patch.dict(os.environ, EAL_DSH_BIN=str(moved)):
            for action in ("start", "restart", "enable"):
                with self.assertRaises(ValueError):
                    service.control(action)
            self.assertEqual(self.unit.route.read_bytes(), original)
            service.control("configure")
        self.assertEqual(service._route(self.unit.route)["EAL_DSH_BIN"], str(moved))
        self.assertFalse(self.commands)
        for invalid in ({"EAL_DSH_BIN": "relative/path"}, {"EXTRA_ENV": "private-example"}):
            data = service._encode(invalid)
            self.unit.route.write_bytes(data)
            with self.assertRaises(ValueError):
                service.control("configure")
            self.assertEqual(self.unit.route.read_bytes(), data)

    def test_offline_reconfigure_after_independent_home_removed(self):
        try:
            import_module("equity_agent_lab.workbench.models")
        except ImportError:
            self.skipTest("独立模型需要安装工作台依赖")
        before, after = self.home / "old", self.home / "replacement"
        before.mkdir()
        route = {"EAL_DSH_ENABLED": "1", "EAL_DSH_PROVIDER": "fixture", "EAL_DSH_MODEL": "demo"}
        with patch.dict(os.environ, route, EAL_DSH_HOME=str(before)):
            service.control("configure")
        original = self.unit.route.read_bytes()
        before.rmdir()
        with self.assertRaises(ValueError):
            service.control("start")
        with patch.dict(os.environ, route, EAL_DSH_HOME=str(after)):
            with self.assertRaises(ValueError):
                service.control("configure")
            self.assertEqual(self.unit.route.read_bytes(), original)
            after.mkdir()
            service.control("configure")
        self.assertEqual(service._route(self.unit.route)["EAL_DSH_HOME"], str(after))
        self.assertFalse(self.commands)

    def test_reject_unknown_loaded_job_or_listener(self):
        self.source = self.unit.local
        self.assertEqual(service.service_status()["state"], "conflict")
        self.source = None
        service.control("start")
        for replace in (
            lambda out: out.replace(str(self.unit.local), "/other/agent.plist"),
            lambda out: out.replace("_serve", "another_command"),
            lambda out: out.replace("program = ", "program = /other"),
            lambda out: out + "\tpid = 456\n",
            lambda out: "",
        ):
            self.inject = replace
            self.assertEqual(service.service_status()["state"], "conflict")
            with self.assertRaises(service.Conflict):
                service.control("restart")
        self.inject = None
        self.owner = "9000"
        with self.assertRaises(service.Conflict):
            service.control("stop")
        self.assertEqual(self.commands, ["bootstrap"])

    def test_symlinks_or_modified_files_are_preserved(self):
        service.control("enable")
        self.unit.login.write_bytes(b"user setup")
        with self.assertRaises(service.Conflict):
            service.control("disable")
        self.assertEqual(self.unit.login.read_bytes(), b"user setup")
        self.unit.login.unlink()
        self.unit.login.symlink_to(self.unit.local)
        with self.assertRaises(service.Conflict):
            service.control("disable")
        self.assertTrue(self.unit.login.is_symlink())
        self.unit.login.unlink()
        self.unit.route.unlink()
        self.unit.route.symlink_to(self.unit.local)
        with self.assertRaises(service.Conflict):
            service.control("start")
        self.assertFalse(self.commands)

    def test_failures_never_imply_success_or_trigger_a_restart_loop(self):
        for self.fault in ("print", "listeners"):
            status = service.service_status()
            self.assertEqual(status["state"], "unavailable")
            self.assertNotIn("private-example", str(status))
        self.fault = "startup"
        with self.assertRaises(ValueError):
            service.control("start")
        self.assertEqual(self.commands, ["bootstrap"])
        self.pid = None
        self.assertEqual(service.service_status()["state"], "stopped")
        self.pid = "123"
        self.fault = "timeout"
        with self.assertRaises(ValueError):
            service.control("restart")
        self.assertEqual(self.commands, ["bootstrap", "bootout"])
        self.assertTrue(self.unit.local.exists())

    def test_status_is_safe_without_macos(self):
        with patch.object(sys, "platform", "linux"):
            self.assertEqual(service.service_status()["state"], "unavailable")
            with self.assertRaises(ValueError):
                service.control("enable")
        self.assertFalse(self.commands)
