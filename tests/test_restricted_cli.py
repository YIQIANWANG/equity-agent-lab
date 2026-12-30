"""Run the one-shot research CLI without a web server, network, personal data or a model."""
import io
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from optional_deps import workbench_imports

from equity_agent_lab import market
from equity_agent_lab.backtest.strategy import strategy_key
from equity_agent_lab.workbench import research_cli
from equity_agent_lab.workbench.store import Store
from equity_agent_lab.workbench.strategies import create_strategy, strategies

with workbench_imports():
    from equity_agent_lab.workbench import stock_research

ROOT = Path(__file__).resolve().parents[1]
MODULE = "equity_agent_lab.workbench.research_cli"
WINDOW = ["--symbol", "600001.SH", "--start", "2025-01-06", "--end", "2025-01-17"]
STRATEGY = strategy_key("three-down", 1)
HISTORY = ["stock_research", "--scope", "history", *WINDOW]
BACKTEST = ["stock_backtest", "--strategy-id", STRATEGY, *WINDOW]

# Keep the actual entrypoint, CLI parser, provider validation and backtest engine.
# Only replace the upstream transport. An accidental HTTP request fails the test.
_OFFLINE = """
import json, runpy, socket, sys
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0, str(Path.cwd()))
from equity_agent_lab import market
from equity_agent_lab.market import lookup
socket.create_connection = Mock(side_effect=AssertionError("unexpected outbound request"))
bars = json.loads(Path("bars.json").read_text())
bars.update(source="tencent", start="2025-01-06", end="2025-01-17", internal="PRIVATE")
market.get_history = Mock(return_value=bars)
lookup.fetch_json = Mock(return_value=[{"code": "600001", "zwjc": "甲科技", "category": "A股", "other": "PRIVATE"}])
runpy.run_module("equity_agent_lab.workbench.research_cli", run_name="__main__", alter_sys=True)
socket.create_connection.assert_not_called()
"""


class ResearchCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bars = json.loads((ROOT / "tests/fixtures/backtest.json").read_text())
        self.bars.update(start=WINDOW[3], end=WINDOW[5])

    def checkout(self):
        shutil.copytree(ROOT / "equity_agent_lab", self.root / "equity_agent_lab",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "examples/strategies", self.root / "examples/strategies")
        shutil.copy(ROOT / "tests/fixtures/backtest.json", self.root / "bars.json")

    def command(self, *args, offline=False, valid=True):
        entry = ["-I", "-c", _OFFLINE] if offline else ["-m", MODULE]
        result = subprocess.run([sys.executable, "-B", *entry, *args], cwd=self.root,
                                env={"HOME": str(self.root), "TMPDIR": str(self.root)},
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15, check=False)
        self.assertNotIn("PRIVATE", result.stdout + result.stderr)
        self.assertNotIn(str(self.root), result.stdout + result.stderr)
        if valid:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("Traceback", result.stderr)

    def cli(self, *args):
        output = io.StringIO()
        with patch.object(research_cli, "ROOT", self.root), patch.object(Path, "cwd", return_value=self.root), \
                patch.object(socket, "create_connection", side_effect=AssertionError("no outbound requests")), \
                redirect_stdout(output):
            research_cli.main(args)
        text = output.getvalue()
        self.assertNotIn("PRIVATE", text)
        return json.loads(text)

    def reject(self, *args):
        error = io.StringIO()
        with redirect_stderr(error), self.assertRaises(SystemExit) as failed:
            self.cli(*args)
        message = str(failed.exception) + error.getvalue()
        self.assertNotIn("PRIVATE", message)
        self.assertNotIn(str(self.root), message)

    def test_clean_checkout_all_commands_and_actual_backtest(self):
        self.checkout()
        self.assertEqual(self.command("records")["records"], [])
        catalog = self.command("strategies")
        self.assertIn(STRATEGY, {row["id"] for row in catalog})
        self.assertEqual({row["name"] for row in catalog}, {"one-down", "three-down"})
        lookup = self.command("stock_lookup", "--name", "甲科技", offline=True)
        self.assertEqual(lookup["candidates"], [{"symbol": "600001.SH", "name": "甲科技"}])
        stats = self.command(*HISTORY, offline=True)
        self.assertEqual(stats["sections"]["history"]["ma5"], 10.44)
        summary = self.command(*BACKTEST, offline=True)["sections"]["backtest"]
        self.assertEqual(summary["metrics"]["return_pct"], 3.7972)
        self.assertEqual(summary["strategy_id"], STRATEGY)
        self.assertFalse(summary["saved"])
        for field in ("volume_lots", "equity_curve", "orders"):
            self.assertNotIn(field, str([stats, summary]))
        self.assertFalse((self.root / "data").exists())

    def test_existing_storage_is_read_only_and_closed_before_market_fetch(self):
        store = Store(self.root)
        before = store.path.read_bytes()
        self.assertEqual(len(self.cli("strategies")), 2)
        self.assertEqual(store.path.read_bytes(), before)
        self.assertFalse(store.all("strategies"))
        body = json.loads((ROOT / "examples/strategies/three-down.json").read_text())
        custom = create_strategy(store, dict(body, name="自有策略"))
        self.assertEqual(self.cli("strategies"), strategies(store))
        before = store.path.read_bytes()

        def fetch(*args, **kwargs):
            # SQLite cannot acquire an exclusive lock if the CLI still owns a read transaction.
            with store.connection() as connection:
                connection.execute("PRAGMA busy_timeout = 0")
                connection.execute("BEGIN EXCLUSIVE")
            return dict(self.bars, source="tencent")

        with patch.object(market, "get_history", side_effect=fetch):
            report = self.cli("stock_backtest", "--strategy-id", custom["id"], *WINDOW)
        self.assertEqual(report["sections"]["backtest"]["name"], custom["name"])
        self.assertEqual(store.path.read_bytes(), before)
        self.assertFalse((self.root / "data/results").exists())

    def test_invalid_command_exit_and_private_data(self):
        self.checkout()
        self.command("records", "--output", "/PRIVATE.txt", valid=False)
        self.command("stock_lookup", "--name", "../PRIVATE", valid=False)
        self.command("stock_research", "--symbol", "PRIVATE", "--scope", "quote", valid=False)
        self.assertFalse((self.root / "data").exists())

    def test_only_declared_operations_and_unambiguous_arguments(self):
        self.assertEqual(set(research_cli.TOOLS),
                         {"stock_lookup", "stock_research", "stock_backtest", "strategies", "records"})
        for name in ("sample", "replay", "sessions", "send", "stop", "status", "release", "--desktop", "bash"):
            self.reject(name)
        for args in (["stock_lookup", "--name", "../PRIVATE"], ["stock_research", "--symbol", "600001"],
                     ["stock_lookup", "--na", "甲科技"], [*HISTORY, "--symbol", "600002"],
                     [*HISTORY, "--url", "https://PRIVATE.invalid/"], ["records", "--path", "/PRIVATE"],
                     ["stock_research", "--scope", "news", *WINDOW[:-1], "2025-12-01"],
                     [*BACKTEST[:-1], "2020-01-01"], ["stock_backtest", "--strategy-id", "f" * 64, *WINDOW],
                     [*BACKTEST, "--save"], [*BACKTEST, "--strategy", "PRIVATE.json"]):
            with self.subTest(args=args):
                self.reject(*args)
        self.assertFalse((self.root / "data").exists())

    def test_no_access_through_database_or_record_directory_links(self):
        (self.root / "data").symlink_to(self.root, target_is_directory=True)
        for args in (["records"], ["strategies"], BACKTEST):
            self.reject(*args)

    def test_originals_only_accept_bounded_index_queries(self):
        args = ["stock_research", "--scope", "originals", *WINDOW]
        with patch("equity_agent_lab.workbench.originals.check",
                   return_value={"status": "unavailable", "items": [], "warnings": ["无原件"]}) as verify:
            ok = self.cli(*args)
            self.reject(*args, "--url", "https://PRIVATE.invalid/")
        verify.assert_called_once()
        self.assertEqual(ok["sections"]["originals"]["warnings"], ["无原件"])

    def test_scope_registry_matches_service(self):
        schema = research_cli.TOOLS["stock_research"]["inputSchema"]
        self.assertEqual(schema["required"], ["symbol", "scope"])
        self.assertEqual(schema["properties"]["scope"]["enum"],
                         stock_research.Research.model_json_schema()["properties"]["scope"]["enum"])
        for name, model in (("stock_lookup", stock_research.Lookup), ("stock_research", stock_research.Research),
                            ("stock_backtest", stock_research.Backtest)):
            args = research_cli.TOOLS[name]["inputSchema"]
            self.assertFalse(args["additionalProperties"])
            self.assertEqual(set(args["properties"]), set(model.model_fields))
            self.assertEqual(set(args["required"]), set(model.model_json_schema()["required"]))

    def test_online_research_and_backtest_reject_synthetic_bars(self):
        with patch.object(market, "get_history", return_value=self.bars):
            for args in (HISTORY, BACKTEST):
                reply = self.cli(*args)
                self.assertEqual(reply["status"], "unavailable")
                self.assertNotIn("metrics", str(reply))

    def test_missing_data_and_provider_failure_are_not_sampled(self):
        missing = dict(self.bars, source="eastmoney", missing_dates=["2025-01-08"], data=[])
        with patch("equity_agent_lab.market.lookup.fetch_json", return_value=[]), \
                patch.object(market, "get_history", side_effect=[OSError("PRIVATE"), missing]):
            self.assertEqual(self.cli("stock_lookup", "--name", "无结果")["candidates"], [])
            for args, kind in ((HISTORY, "history"), (BACKTEST, "backtest")):
                reply = self.cli(*args)
                self.assertEqual(reply["status"], "unavailable")
                section = reply["sections"][kind]
                self.assertTrue(section["warnings"])
                self.assertNotIn("metrics", section)
