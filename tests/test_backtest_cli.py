"""Offline CLI and storage contract using the published demonstration."""

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from equity_agent_lab.__main__ import main

ROOT = Path(__file__).resolve().parents[1]
STRATEGY = ROOT / "examples/strategies/three-down.json"
HISTORY = (ROOT / "tests/fixtures/backtest.json").read_text(encoding="utf-8")


class BacktestCliTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)

    def cli(self, *args, data=HISTORY, strategy=STRATEGY):
        return subprocess.run(
            [sys.executable, "-B", "-m", "equity_agent_lab", "backtest",
             "--strategy", str(strategy), "--stdin", *args],
            text=True, capture_output=True, check=False, input=data, cwd=self.work,
            env=dict(os.environ, PYTHONPATH=str(ROOT)),
        )

    def test_default_is_compact_and_writes_nothing(self):
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["metrics"]["final_cash"], 10379.72)
        self.assertNotIn("equity_curve", report)
        self.assertNotIn("orders", report)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_explicit_save_keeps_strategy_and_ledger_only(self):
        data = json.loads(HISTORY)
        data["raw"] = "PRIVATE_RESPONSE"
        for flags in (["--details", "--save"], ["--save"]):
            result = self.cli(*flags, data=json.dumps(data))
            self.assertEqual(result.returncode, 0, result.stderr)
            if "--details" in flags:
                self.assertEqual(len(json.loads(result.stdout)["equity_curve"]), 10)
        files = list(self.work.rglob("*.json"))
        self.assertEqual(len(files), 1)
        text = files[0].read_text(encoding="utf-8")
        saved = json.loads(text)
        self.assertEqual(saved["strategy"]["version"], 1)
        self.assertEqual(len(saved["orders"]), 2)
        self.assertIn(saved["run_sha256"], files[0].name)
        for field in ("PRIVATE_RESPONSE", "equity_curve", "volume_lots", '"high"', '"low"'):
            self.assertNotIn(field, text)
        files[0].write_text("do not replace", encoding="utf-8")
        self.assertNotEqual(self.cli("--save").returncode, 0)
        self.assertEqual(files[0].read_text(encoding="utf-8"), "do not replace")

    def test_duplicate_fields_invalid_strategy_and_bad_basis_never_write(self):
        for data in ('{"source": 1, "source": 2}', "PRIVATE_RESPONSE",
                     HISTORY.replace('"none"', '"forward"')):
            result = self.cli("--save", data=data)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertNotIn("PRIVATE_RESPONSE", result.stderr)
        config = self.work / "invalid.json"
        config.write_text('{"schema_version": 0}', encoding="utf-8")
        self.assertEqual(self.cli("--save", strategy=config).returncode, 2)
        self.assertFalse((self.work / "data/results").exists())

    @patch("equity_agent_lab.market.get_history")
    def test_direct_fetch_requests_unadjusted_m1_data(self, get_history):
        get_history.return_value = json.loads(HISTORY)
        args = ["lab", "backtest", "--strategy", str(STRATEGY), "--symbol", "600001.SH",
                "--start", "2025-01-06", "--end", "2025-01-17", "--details"]
        out = io.StringIO()
        with patch("sys.argv", args), redirect_stdout(out):
            main()
        get_history.assert_called_once_with("600001.SH", "2025-01-06", "2025-01-17", adjustment="none")
        self.assertEqual(json.loads(out.getvalue()), json.loads(self.cli("--details").stdout))
