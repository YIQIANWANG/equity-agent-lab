import fcntl
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from optional_deps import workbench_imports

with workbench_imports():
    from equity_agent_lab.workbench import dsh_home, models, runtime
    from equity_agent_lab.workbench.store import Store


class HomeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.data = self.root / "data"
        self.data.mkdir()
        self.dest = self.data / "dsh-home"
        self.old = self.root / ".equity-lab-dsh"
        for ctx in (patch.object(Path, "home", return_value=self.root),
                    patch.object(runtime, "ROOT", self.root),
                    patch.dict("os.environ", {}, clear=True)):
            ctx.start()
            self.addCleanup(ctx.stop)

    def old_session(self):
        (self.old / "sessions").mkdir(parents=True)
        (self.old / "sessions/test").write_text("fixture")

    def test_new_install_and_existing_route_identity(self):
        gpt = {"id": "gpt-fixture", "contextWindow": 8192, "maxTokens": 200}
        (self.data / "desktop-gpt.json").write_text(json.dumps(gpt))
        catalog = models.Catalog(Store(self.root))
        old = models.Route(models.GPT(model="gpt-fixture", contextWindow=8192, maxTokens=200),
                           "builtin", self.old)
        self.assertEqual(catalog.resolve(old.id).home, self.dest)
        _, env, params = runtime._launch(gpt)
        self.assertEqual(env["DSH_HOME"], str(self.dest))
        self.assertEqual(params["cwd"], str(self.root))
        self.assertFalse(self.old.exists())

    def test_copy_lock_verify_and_rollback(self):
        self.old_session()
        with self.assertRaises(ValueError):
            dsh_home.prepare(self.root)
        with (self.data / "server.lock").open("a") as fp:
            fcntl.flock(fp, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                dsh_home.migrate(self.root, "copy")
        dsh_home.migrate(self.root, "copy")
        dsh_home.migrate(self.root, "verify")
        with self.assertRaises(ValueError):
            dsh_home.migrate(self.root, "copy")
        dsh_home.migrate(self.root, "rollback")
        self.assertFalse(self.dest.exists())
        self.assertEqual((self.old / "sessions/test").read_text(), "fixture")

    def test_refuse_aliases_and_divergence(self):
        self.old_session()
        bad = self.old / "bad"
        bad.symlink_to(self.data)
        with self.assertRaises(ValueError):
            dsh_home.migrate(self.root, "copy")
        bad.unlink()
        dsh_home.migrate(self.root, "copy")
        (self.dest / "x").touch()
        for action in ("rollback", "retire"):
            with self.assertRaises(ValueError):
                dsh_home.migrate(self.root, action)
        (self.dest / "x").unlink()
        dsh_home.migrate(self.root, "retire")
        self.assertTrue((self.dest / "sessions/test").exists())
        self.assertFalse(self.old.exists())

    def test_reject_symlinked_destination(self):
        self.dest.symlink_to(self.root)
        with self.assertRaises(ValueError):
            dsh_home.prepare(self.root)
