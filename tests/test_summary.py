import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from equity_agent_lab.engines import summarize
from equity_agent_lab.providers import read_series

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = (ROOT / "tests/fixtures/synthetic.json").read_text(encoding="utf-8")


class SummaryTest(unittest.TestCase):
    def test_peak_precedes_trough(self):
        data = json.loads(EXAMPLE)
        for prices, drawdown in [
            ([100, 120, 90, 110], 25),
            ([80, 90, 100, 110], 0),
            ([80, 100, 90, 200], 10),
            ([100, 80, 70, 60], 40),
        ]:
            with self.subTest(prices=prices):
                for row, price in zip(data["closes"], prices):
                    row[1] = price
                summary = summarize(read_series(io.StringIO(json.dumps(data))))
                self.assertEqual(summary.max_drawdown_pct, drawdown)

    def test_fingerprint_tracks_values_and_basis(self):
        def fingerprint(text):
            return read_series(io.StringIO(text)).fingerprint()

        baseline = fingerprint(EXAMPLE)
        self.assertEqual(baseline, fingerprint(EXAMPLE.replace("120]", "120.00]")))
        self.assertNotEqual(baseline, fingerprint(EXAMPLE.replace("120]", "121]")))
        precise = EXAMPLE.replace("100]", "100.0000000000000000000000000001]")
        self.assertNotEqual(baseline, fingerprint(precise))
        self.assertNotEqual(baseline, fingerprint(EXAMPLE.replace("none", "forward")))

    def test_reject_bad_input(self):
        for value in ["null", "true", "0", "-1", "NaN", "Infinity", '"100"']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                read_series(io.StringIO(EXAMPLE.replace("100]", value + "]")))
        for day in ["2025-01-05", "2025-01-06", "2025-02-30"]:
            with self.subTest(day=day), self.assertRaises(ValueError):
                read_series(io.StringIO(EXAMPLE.replace("2025-01-07", day)))

    def run_cli(self, cwd, *args, data=EXAMPLE, umask=-1):
        return subprocess.run(
            [sys.executable, "-B", "-m", "equity_agent_lab", "summarize", *args],
            cwd=cwd, umask=umask, env=dict(os.environ, PYTHONPATH=str(ROOT)), input=data,
            capture_output=True, check=False, text=True,
        )

    def test_program_only_saves_summary_on_request(self):
        with TemporaryDirectory() as tmp:
            run = self.run_cli(tmp)
            self.assertEqual(run.returncode, 0, run.stderr)
            summary = json.loads(run.stdout)
            self.assertEqual(summary["return_pct"], 10.0)
            self.assertEqual(summary["max_drawdown_pct"], 25.0)
            self.assertEqual(list(Path(tmp).iterdir()), [])
            self.assertEqual(set(summary), {
                "symbol", "source", "currency", "adjustment", "start", "end",
                "observations", "return_pct", "max_drawdown_pct", "input_sha256", "method",
            })

            for _ in range(2):
                saved = self.run_cli(tmp, "--save")
                self.assertEqual(saved.returncode, 0, saved.stderr)
            files = [p for p in Path(tmp).rglob("*") if p.is_file()]
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0].parent, Path(tmp) / "data/results")
            self.assertEqual(files[0].read_text(encoding="utf-8"), run.stdout)
            files[0].write_text("keep", encoding="utf-8")
            self.assertNotEqual(self.run_cli(tmp, "--save").returncode, 0)
            self.assertEqual(files[0].read_text(encoding="utf-8"), "keep")

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_cli_first_save_protects_personal_data_directory(self):
        with TemporaryDirectory() as tmp:
            run = self.run_cli(tmp, "--save", umask=0o022)
            self.assertEqual(run.returncode, 0, run.stderr)
            for name in ("data", "data/results"):
                self.assertEqual((Path(tmp) / name).stat().st_mode & 0o777, 0o700)

    def test_save_refuses_symlink_directory(self):
        with TemporaryDirectory() as tmp:
            other = Path(tmp) / "other"
            other.mkdir()
            (Path(tmp) / "data").mkdir()
            (Path(tmp) / "data/results").symlink_to(other, target_is_directory=True)
            run = self.run_cli(tmp, "--save")
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual(list(other.iterdir()), [])

    def test_save_refuses_linked_personal_data(self):
        with TemporaryDirectory() as tmp, TemporaryDirectory() as dest:
            other = Path(dest)
            (Path(tmp) / "data").symlink_to(other, target_is_directory=True)
            run = self.run_cli(tmp, "--save")
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual(list(other.iterdir()), [])

    def test_invalid_input_never_saved_or_echoed(self):
        with TemporaryDirectory() as tmp:
            data = json.loads(EXAMPLE)
            data["raw"] = "PRIVATE_RESPONSE"
            run = self.run_cli(tmp, "--save", data=json.dumps(data))
            self.assertNotEqual(run.returncode, 0)
            self.assertNotIn("PRIVATE_RESPONSE", run.stdout + run.stderr)
            self.assertEqual(list(Path(tmp).iterdir()), [])
