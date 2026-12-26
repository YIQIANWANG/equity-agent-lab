"""Exercise M3 to M4 handoffs in the CLI using only synthetic inputs."""

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from equity_agent_lab.__main__ import main

ROOT = Path(__file__).resolve().parents[1]
BRIEF = ROOT / "tests/fixtures/analysis.json"
DATA = ROOT / "tests/fixtures/disclosures.json"
RESEARCH = (ROOT / "tests/fixtures/research.json").read_text(encoding="utf-8")
PLAN_ARGS = ("--plan", ROOT / "examples/screen.json", "--stdin")


class AnalysisCliTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        network = patch("equity_agent_lab.market.common.urlopen", side_effect=AssertionError("offline"))
        request = network.start()
        self.addCleanup(network.stop)
        self.addCleanup(request.assert_not_called)
        self.selection = self.cli("screen", *PLAN_ARGS, stdin=RESEARCH)

    def cli(self, *args, stdin="", error=False):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["lab", *map(str, args)]), patch.object(sys, "stdin", io.StringIO(stdin)), \
                redirect_stdout(out), redirect_stderr(err):
            if error:
                with self.assertRaises(SystemExit) as status:
                    main()
                self.assertEqual(status.exception.code, 2)
                self.assertEqual(out.getvalue(), "")
            else:
                main()
        self.assertNotIn("PRIVATE_RESPONSE", out.getvalue() + err.getvalue())
        return out.getvalue()

    def analyze(self, selection="-", brief=BRIEF, data=DATA, *, stdin=None, save=False, error=False):
        return self.cli("analyze", "--selection", selection, "--brief", brief, "--data", data,
                        *(["--save"] if save else []), stdin=self.selection if stdin is None else stdin,
                        error=error)

    def test_piped_screen_default_has_no_files_and_preserves_conflicts(self):
        report = json.loads(self.analyze())
        self.assertEqual(report["method"], "joint-review-v1")
        self.assertTrue(report["synthetic"])
        self.assertEqual(report["selection"]["run_sha256"], json.loads(self.selection)["run_sha256"])
        self.assertEqual(report["evidence_through"], "2025-01-08")
        first, second = report["companies"]
        self.assertEqual([first["symbol"], second["symbol"]], ["600036.SH", "000001.SZ"])
        self.assertEqual(first["financials"]["metrics"]["profit_yoy_pct"], 15)
        self.assertEqual(first["industry"]["comparisons"]["profit_yoy_pct"]["spread_pp"], 5)
        self.assertEqual(first["valuation"]["model"], "ddm")
        self.assertEqual(second["status"], "conflict")
        self.assertTrue(second["disclosures"]["conflicts"])
        self.assertIsNone(second["valuation"])
        self.assertEqual(list(Path.cwd().iterdir()), [])

    def test_saved_holdout_and_each_single_pipe_reproduce_screen_review(self):
        holdout = json.loads(self.cli(
            "validate", *PLAN_ARGS, "--strategy", ROOT / "examples/strategies/one-down.json",
            "--strategy", ROOT / "examples/strategies/three-down.json", "--train-end", "2025-01-17",
            "--end", "2025-01-24", "--save", stdin=RESEARCH,
        ))
        path = Path("data/results") / f"holdout-v1-{holdout['run_sha256']}.json"
        expected = json.loads(self.analyze())
        for brief, data, stdin in ((BRIEF, DATA, ""), ("-", DATA, BRIEF.read_text(encoding="utf-8")),
                                   (BRIEF, "-", DATA.read_text(encoding="utf-8"))):
            self.assertEqual(json.loads(self.analyze(path, brief, data, stdin=stdin)), expected)
        self.assertEqual(list(path.parent.iterdir()), [path])

    def test_save_idempotent_without_source_documents_or_input_values(self):
        report = json.loads(self.analyze(save=True))
        path = Path("data/results") / f"joint-review-v1-{report['run_sha256']}.json"
        text = path.read_text(encoding="utf-8")
        self.assertEqual(json.loads(text), report)
        self.assertEqual(json.loads(self.analyze(save=True)), report)
        self.assertEqual(path.read_text(encoding="utf-8"), text)
        self.assertEqual(list(path.parent.iterdir()), [path])
        for field in ('"title"', '"value"', '"dividend_per_share"', '"valuations"',
                      '"data"', '"histories"', '"factors"', '"volume_lots"', "110000000", "23000000"):
            self.assertNotIn(field, text)
        disclosures = json.loads(DATA.read_text(encoding="utf-8"))
        for index in disclosures["announcements"].values():
            for item in index["data"]:
                self.assertNotIn(item["title"], text)
        path.write_text("preserve", encoding="utf-8")
        self.analyze(save=True, error=True)
        self.assertEqual(path.read_text(encoding="utf-8"), "preserve")

    def test_invalid_inputs_never_fetch_or_write(self):
        selection = Path("selection.json")
        selection.write_text(self.selection, encoding="utf-8")
        for args in (("-", "-", DATA), ("-", BRIEF, "-"), (selection, "-", "-")):
            self.analyze(*args, save=True, error=True)
        for flags in ((), ("--online", "--data", DATA), ("--online",)):
            self.cli("analyze", "--selection", selection, "--brief", BRIEF, "--save", *flags, error=True)
        for args, key, valid in (
            (("-", BRIEF, DATA), "method", self.selection),
            ((selection, "-", DATA), "period", BRIEF.read_text(encoding="utf-8")),
            ((selection, BRIEF, "-"), "financials", DATA.read_text(encoding="utf-8")),
        ):
            duplicate = valid.replace("{", '{"' + key + '":"PRIVATE_RESPONSE",', 1)
            for malformed in ("", "null", duplicate):
                self.analyze(*args, stdin=malformed, save=True, error=True)
        self.assertFalse(Path("data/results").exists())
