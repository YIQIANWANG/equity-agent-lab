"""Offline contracts for the published screening and holdout examples."""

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
PLAN = ROOT / "examples/screen.json"
BUNDLE = (ROOT / "tests/fixtures/research.json").read_text(encoding="utf-8")
VALIDATION = (
    "--strategy", str(ROOT / "examples/strategies/one-down.json"),
    "--strategy", str(ROOT / "examples/strategies/three-down.json"),
    "--train-end", "2025-01-17", "--end", "2025-01-24",
)


class ResearchCliTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        network = patch("equity_agent_lab.market.common.urlopen", side_effect=AssertionError("offline"))
        request = network.start()
        self.addCleanup(network.stop)
        self.addCleanup(request.assert_not_called)

    def cli(self, command, *flags, plan=PLAN, data=BUNDLE, error=False):
        args = ["lab", command, "--plan", str(plan), *flags]
        if command == "validate":
            args.extend(VALIDATION)
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", args), patch.object(sys, "stdin", io.StringIO(data)), \
                redirect_stdout(out), redirect_stderr(err):
            if error:
                with self.assertRaises(SystemExit) as exit_status:
                    main()
                self.assertEqual(exit_status.exception.code, 2)
            else:
                main()
        self.assertNotIn("PRIVATE_RESPONSE", out.getvalue() + err.getvalue())
        if error:
            self.assertEqual(out.getvalue(), "")
            return
        return json.loads(out.getvalue())

    def test_examples_share_the_same_selection_and_do_not_write(self):
        screen = self.cli("screen", "--stdin")
        self.assertEqual(screen["selected"], ["600036.SH", "000001.SZ"])
        self.assertEqual(screen["excluded"][0]["symbol"], "600519.SH")
        self.assertAlmostEqual(screen["ranking"][0]["factors"]["momentum_pct"], -5.66037736)
        report = self.cli("validate", "--stdin")
        self.assertEqual(report["selection"], screen)
        self.assertEqual(report["benchmark"], "000300.SH")
        self.assertEqual(report, self.cli("validate", "--stdin", "--benchmark", "000300.SH"))
        train, test = report["training"], report["out_of_sample"]
        self.assertEqual([r["strategy"]["name"] for r in train["results"]], ["one-down", "three-down"])
        self.assertEqual(train["winner"], {"name": "three-down", "version": 1})
        self.assertEqual((train["end"], test["anchor"], test["start"], test["end"]),
                         ("2025-01-17", "2025-01-17", "2025-01-20", "2025-01-24"))
        self.assertEqual(len(test["results"]), 1)
        result = test["results"][0]
        self.assertEqual(result["strategy"]["name"], train["winner"]["name"])
        self.assertEqual(result["portfolio"]["return_pct"], 0.4548)
        self.assertAlmostEqual(result["excess_return_pp"], 2.434998)
        self.assertEqual(list(Path.cwd().iterdir()), [])

    def test_save_keeps_results_and_hashes_but_no_raw_quotes_or_financial_values(self):
        config = json.loads(PLAN.read_text(encoding="utf-8"))
        config["report_period"] = "2024-09-30"
        config["filters"]["revenue"] = {"min": 1}
        plan = Path("financial-plan.json")
        plan.write_text(json.dumps(config), encoding="utf-8")
        bundle = json.loads(BUNDLE)
        bundle["financials"] = {}
        for symbol, history in bundle["histories"].items():
            history["data"][0]["raw"] = "PRIVATE_RESPONSE"
            bundle["financials"][symbol] = {
                "kind": "financials", "source": "synthetic", "report": "RPT_F10_FINANCE_MAINFINADATA",
                "symbol": symbol, "market": history["market"], "period": config["report_period"],
                "currency": "CNY", "timezone": "Asia/Shanghai", "as_of": "2025-01-08",
                "notice_date": "2024-10-30", "update_date": "2024-11-01", "raw": "PRIVATE_RESPONSE",
                "data": {"revenue": {"field": "TOTALOPERATEREVE", "unit": "CNY", "value": 938615729}},
            }
        expected_paths = set()
        for command in ("screen", "validate"):
            args = (command, "--stdin", "--save")
            data = json.dumps(bundle)
            report = self.cli(*args, plan=plan, data=data)
            path = Path("data/results") / f"{report['method']}-{report['run_sha256']}.json"
            expected_paths.add(path)
            text = path.read_text(encoding="utf-8")
            self.assertEqual(report, self.cli(*args, plan=plan, data=data))
            self.assertEqual(path.read_text(encoding="utf-8"), text)
            for row in report.get("selection", report)["ranking"]:
                self.assertEqual(row.pop("factors")["revenue"], 938615729)
            self.assertEqual(json.loads(text), report)
            for field in ("938615729", "PRIVATE_RESPONSE", "TOTALOPERATEREVE", "volume_lots",
                          '"close"', '"histories"', '"financials"', '"equity_curve"'):
                self.assertNotIn(field, text)
        self.assertEqual(set(Path("data/results").iterdir()), expected_paths)

    def test_missing_or_conflicting_mode_and_invalid_stdin_never_fetch_or_save(self):
        # A last-key-wins parser would turn this back into a fully valid input.
        duplicate = BUNDLE.replace("{", '{"sessions": "PRIVATE_RESPONSE",', 1)
        for command in ("screen", "validate"):
            self.cli(command, "--save", error=True)
            self.cli(command, "--stdin", "--online", "--save", error=True)
            for data in ("", "null", "{}", "PRIVATE_RESPONSE", duplicate):
                self.cli(command, "--stdin", "--save", data=data, error=True)
        self.cli("validate", "--stdin", "--benchmark", "000001.SH", "--save", error=True)
        self.assertFalse(Path("data/results").exists())
