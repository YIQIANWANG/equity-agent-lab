"""Atomic publication and the existing JSON contracts, using synthetic results."""

import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from equity_agent_lab import storage
from equity_agent_lab.backtest import run_backtest
from equity_agent_lab.research import screen

ROOT = Path(__file__).resolve().parents[1]
METHOD, DIGEST = "test-v1", "a" * 64
TEXT = '{"result": "合成结果"}\n'


def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


class StorageTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name) / "results"
        self.path = self.directory / f"{METHOD}-{DIGEST}.json"

    def write(self, text=TEXT):
        return storage._write(self.directory, METHOD, DIGEST, text)

    def test_project_tmp_is_private_and_other_tasks_survive_cleanup(self):
        project = self.directory.parent
        root = project / "tmp"
        root.mkdir()
        other = root / "other-task"
        other.mkdir()
        with patch.object(Path, "cwd", return_value=project):
            link = os.link
            for failed in (True, False):
                def check_stage(src, *args, failed=failed, **kwargs):
                    staged = Path(src)
                    self.assertEqual(staged.parent.parent, root)
                    self.assertEqual(staged.read_text(encoding="utf-8"), TEXT)
                    self.assertEqual(list(self.directory.iterdir()), [])
                    if failed:
                        raise OSError("simulated publication failure")
                    return link(src, *args, **kwargs)

                with patch.object(storage.os, "link", side_effect=check_stage):
                    if failed:
                        with self.assertRaises(OSError):
                            self.write()
                    else:
                        self.assertEqual(self.write(), self.path)
                self.assertEqual(list(root.iterdir()), [other])

    def test_refuse_redirected_project_tmp(self):
        project = self.directory.parent
        other = project / "other"
        other.mkdir()
        (project / "tmp").symlink_to(other, target_is_directory=True)
        with patch.object(Path, "cwd", return_value=project), self.assertRaisesRegex(ValueError, "软链接"):
            self.write()
        self.assertFalse(self.path.exists())
        self.assertEqual(list(other.iterdir()), [])

    def race(self, bodies):
        # All writers must finish their private files before anyone can publish.
        gate = Barrier(len(bodies), timeout=10)
        link = os.link

        def publish(*args, **kwargs):
            self.assertFalse(self.path.exists())
            gate.wait()
            return link(*args, **kwargs)

        def write_one(text):
            try:
                self.assertEqual(self.write(text), self.path)
                return True
            except FileExistsError:
                return False

        with patch.object(storage.os, "link", side_effect=publish), \
                ThreadPoolExecutor(max_workers=len(bodies)) as workers:
            success = list(workers.map(write_one, bodies))
        self.assertEqual(list(self.directory.iterdir()), [self.path])
        return success

    def test_concurrent_identical_publications(self):
        bodies = [TEXT] * 6
        self.assertEqual(self.race(bodies), [True] * len(bodies))
        self.assertEqual(self.path.read_text(encoding="utf-8"), TEXT)

    def test_concurrent_conflict_keeps_one_complete_result(self):
        bodies = [json.dumps({"value": str(i) * 100000}) for i in range(4)]
        success = self.race(bodies)
        self.assertEqual(sum(success), 1)
        self.assertEqual(self.path.read_text(encoding="utf-8"), bodies[success.index(True)])

    def test_retry_preserves_mtime_and_conflict_is_not_overwritten(self):
        path = self.write()
        os.utime(path, (1000000000, 1000000000))
        before = path.stat()
        self.assertEqual(self.write(), path)
        with self.assertRaises(FileExistsError):
            self.write("{}\n")
        self.assertTrue(os.path.samestat(before, path.stat()))
        self.assertEqual(before.st_mtime_ns, path.stat().st_mtime_ns)
        self.assertEqual(self.path.read_text(encoding="utf-8"), TEXT)

    def test_interrupted_stage_or_publication_never_exposes_partial_json(self):
        with self.assertRaises(UnicodeEncodeError):
            self.write("partial\ud800")
        self.assertEqual(list(self.directory.iterdir()), [])

        def fail_sync(fd):
            os.ftruncate(fd, 1)
            self.assertFalse(self.path.exists())
            raise OSError("simulated I/O failure")

        with patch.object(storage.os, "fsync", side_effect=fail_sync), self.assertRaises(OSError):
            self.write()
        self.assertEqual(list(self.directory.iterdir()), [])
        with patch.object(storage.os, "link", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.write()
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertEqual(self.write(), self.path)

    def test_interrupt_after_link_keeps_complete_result_and_removes_stage(self):
        link = os.link

        def interrupt(*args, **kwargs):
            link(*args, **kwargs)
            raise KeyboardInterrupt

        with patch.object(storage.os, "link", side_effect=interrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.write()
        self.assertEqual(list(self.directory.iterdir()), [self.path])
        self.assertEqual(self.path.read_text(encoding="utf-8"), TEXT)
        self.assertEqual(self.write(), self.path)

    def test_refuse_symlinks_including_same_content_and_dangling_targets(self):
        other = self.directory.parent / "other"
        other.mkdir()
        try:
            self.directory.symlink_to(other, target_is_directory=True)
        except (NotImplementedError, OSError):
            self.skipTest("Symbolic link creation is unavailable")
        with self.assertRaises(ValueError):
            self.write()
        self.assertEqual(list(other.iterdir()), [])
        self.directory.unlink()
        self.directory.mkdir()
        target = other / self.path.name
        self.path.symlink_to(target)
        with self.assertRaises(FileExistsError):
            self.write()
        self.assertFalse(target.exists())
        target.write_text(TEXT, encoding="utf-8")
        with self.assertRaises(FileExistsError):
            self.write()
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(target.read_text(encoding="utf-8"), TEXT)

    def test_filtered_records_preserve_input_and_serialized_format(self):
        backtest = run_backtest(load("examples/strategies/three-down.json"), load("tests/fixtures/backtest.json"))
        selection = screen(load("examples/screen.json"), data=load("tests/fixtures/research.json"))
        holdout = {"method": "holdout-v1", "run_sha256": DIGEST, "selection": selection}
        for result, record, save, sorted_keys in (
            (backtest, storage.backtest_record, storage.save_backtest, False),
            (selection, storage.research_record, storage.save_research, True),
            (holdout, storage.research_record, storage.save_research, True),
        ):
            before = deepcopy(result)
            summary = record(result)
            self.assertNotIn("equity_curve", summary)
            if sorted_keys:
                for row in summary.get("selection", summary)["ranking"]:
                    self.assertEqual(set(row), {"rank", "symbol"})
            expected = json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=sorted_keys)
            self.assertEqual(save(result, self.directory).read_text(encoding="utf-8"), expected + "\n")
            self.assertEqual(result, before)
