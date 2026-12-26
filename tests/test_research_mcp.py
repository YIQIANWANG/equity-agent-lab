"""Exercise the production MCP stdin loop over a private, loopback-only HTTP service."""
import json
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from lab_case import create_app

from equity_agent_lab import market
from equity_agent_lab.workbench.strategies import strategies

ROOT = Path(__file__).resolve().parents[1]
WINDOW = {"symbol": "600001.SH", "start": "2025-01-06", "end": "2025-01-17"}

# Set the module globals before its first stdin read. Run the real __main__
# loop, with a second guard against any connection outside the fixture.
_STDIO = """
import runpy, socket, sys
from pathlib import Path
sys.path.insert(0, sys.argv.pop(1))
port = int(sys.argv.pop(1))
connect = socket.create_connection
def local(address, *args, **kwargs):
    if address != ("127.0.0.1", port):
        raise AssertionError("unexpected MCP destination")
    return connect(address, *args, **kwargs)
socket.create_connection = local
def lines(stream):
    module = sys.modules["__main__"]
    module.BASE = "http://127.0.0.1:%d/api" % port
    module.ROOT = Path.cwd()
    yield from stream
sys.stdin = lines(sys.stdin)
runpy.run_module("equity_agent_lab.workbench.mcp", run_name="__main__", alter_sys=True)
"""


def call(tool, **args):
    return {"method": "tools/call", "params": {"name": tool, "arguments": args}}


def data(reply):
    return json.loads(reply["result"]["content"][0]["text"])


class ResearchMCP(unittest.TestCase):
    def setUp(self):
        import uvicorn

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        app = create_app(self.root, run=AsyncMock(side_effect=AssertionError("no model")), bridge=False)
        self.store = app.state.store
        self.strategy = next(s["id"] for s in strategies(self.store) if s["name"] == "three-down")
        sock = socket.socket()
        self.addCleanup(sock.close)
        sock.bind(("127.0.0.1", 0))
        self.port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(setattr, server, "should_exit", True)
        for _ in range(300):
            if server.started:
                break
            time.sleep(.01)
        self.assertTrue(server.started)

    def rpc(self, *messages, desktop=False):
        frames = [dict(msg, id=i, jsonrpc="2.0") for i, msg in enumerate(messages, 1)]
        args = [sys.executable, "-I", "-B", "-c", _STDIO, str(ROOT), str(self.port)]
        if desktop:
            args.append("--desktop")
        # Only the child MCP process may initiate connections. Unexpected market
        # calls in the server (including a new source) must never reach the net.
        with patch.object(socket, "create_connection", side_effect=AssertionError("no upstream")) as outbound:
            result = subprocess.run(args, cwd=self.root, env={"HOME": str(self.root), "TMPDIR": str(self.root)},
                                    input="".join(json.dumps(x) + "\n" for x in frames),
                                    capture_output=True, text=True, timeout=10, check=True)
            outbound.assert_not_called()
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([r["id"] for r in replies], [f["id"] for f in frames])
        self.assertNotIn("PRIVATE", result.stdout + result.stderr)
        return replies

    def test_originals_only_accept_bounded_index_queries(self):
        with patch("equity_agent_lab.workbench.originals.check",
                   return_value={"status": "unavailable", "items": [], "warnings": ["无原件"]}) as verify:
            ok, invalid = self.rpc(call("stock_research", scope="originals", **WINDOW),
                                   call("stock_research", scope="originals", url="https://evil.invalid/", **WINDOW))
        verify.assert_called_once()
        self.assertIn("无原件",ok["result"]["content"][0]["text"])
        self.assertTrue(invalid["result"]["isError"])

    def test_end_to_end_research_and_real_backtest(self):
        # Shape a public-source response from the repository's synthetic daily bars.
        bars = json.loads((ROOT / "tests/fixtures/backtest.json").read_text())
        bars.update(WINDOW, source="tencent", internal="PRIVATE")
        matches = [{"code": "600001", "zwjc": "甲科技", "category": "A股", "other": "PRIVATE"}]
        with patch("equity_agent_lab.market.lookup.fetch_json", return_value=matches), \
                patch.object(market, "get_history", return_value=bars) as history:
            init, catalog, lookup, stats, simulation = self.rpc(
                {"method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"method": "tools/list"}, call("stock_lookup", name="甲科技"),
                call("stock_research", scope="history", **WINDOW),
                call("stock_backtest", strategy_id=self.strategy, **WINDOW))
        self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")
        schemas = {t["name"]: t["inputSchema"] for t in catalog["result"]["tools"]}
        self.assertEqual(set(schemas["stock_research"]["required"]), {"symbol", "scope"})
        self.assertNotIn("send", schemas)
        self.assertEqual(data(lookup)["candidates"], [{"symbol": WINDOW["symbol"], "name": "甲科技"}])
        self.assertEqual(data(stats)["sections"]["history"]["ma5"], 10.44)
        summary = data(simulation)["sections"]["backtest"]
        self.assertEqual(summary["metrics"]["return_pct"], 3.7972)
        self.assertEqual(summary["strategy_id"], self.strategy)
        self.assertFalse(summary["saved"])
        self.assertEqual(history.call_count, 2)
        for field in ("volume_lots", "equity_curve", "orders"):
            self.assertNotIn(field, str([stats, simulation]))
        self.assertFalse((self.root / "data/results").exists())
        self.assertEqual(self.store.all("charts"), [])

    def test_demo_tools_are_unavailable_even_to_legacy_clients(self):
        tools, sample, replay = self.rpc({"method": "tools/list"},
                                         call("sample", strategy_id=self.strategy, mode="single"), call("replay"))
        self.assertEqual({tool["name"] for tool in tools["result"]["tools"]},
                         {"stock_lookup", "stock_research", "stock_backtest", "strategies", "records"})
        for reply in (sample, replay):
            self.assertEqual(reply["error"]["code"], -32601)

    def test_boundaries_and_permissions(self):
        import httpx2

        with httpx2.Client(base_url=f"http://127.0.0.1:{self.port}", trust_env=False) as client:
            for path in ("lookup", "stock", "backtest"):
                self.assertEqual(client.post("/api/research/" + path, json={}).status_code, 403)
        invalid = self.rpc(
            call("stock_lookup", name="../other"), call("stock_research", symbol="600001"),
            call("stock_research", symbol="600001", scope="quote", url="https://PRIVATE.invalid"),
            call("stock_research", symbol="600001", scope="news", start="2024-01-01", end="2025-01-01"),
            call("stock_backtest", strategy_id=self.strategy, **dict(WINDOW, end="2020-01-01")),
            call("stock_backtest", strategy_id="f" * 64, **WINDOW),
            call("stock_backtest", strategy_id=self.strategy, save=True, **WINDOW))
        for reply in invalid:
            self.assertTrue(reply["result"]["isError"])
        for reply in self.rpc(call("stock_lookup", name="甲科技"), call("stock_research", scope="history", **WINDOW),
                              call("stock_backtest", strategy_id=self.strategy, **WINDOW), desktop=True):
            self.assertEqual(reply["error"]["code"], -32601)
        self.assertFalse((self.root / "data/results").exists())

    def test_online_research_and_backtest_reject_synthetic_bars(self):
        bars = json.loads((ROOT / "tests/fixtures/backtest.json").read_text())
        bars.update(WINDOW, source="synthetic")
        with patch.object(market, "get_history", return_value=bars):
            history, simulation = self.rpc(
                call("stock_research", scope="history", **WINDOW),
                call("stock_backtest", strategy_id=self.strategy, **WINDOW))
        for reply in (history, simulation):
            self.assertEqual(data(reply)["status"], "unavailable")
            self.assertNotIn("metrics", data(reply))

    def test_missing_data_and_provider_failure_are_not_sampled(self):
        missing = dict(WINDOW, source="eastmoney", currency="CNY", adjustment="none",
                       missing_dates=["2025-01-08"], data=[])
        with patch("equity_agent_lab.market.lookup.fetch_json", return_value=[]), \
                patch.object(market, "get_history", side_effect=[OSError("PRIVATE"), missing]):
            lookup, history, simulation = self.rpc(
                call("stock_lookup", name="无结果"), call("stock_research", scope="history", **WINDOW),
                call("stock_backtest", strategy_id=self.strategy, **WINDOW))
        self.assertEqual(data(lookup)["candidates"], [])
        for reply, kind in ((history, "history"), (simulation, "backtest")):
            self.assertEqual(data(reply)["status"], "unavailable")
            section = data(reply)["sections"][kind]
            self.assertTrue(section["warnings"])
            self.assertNotIn("metrics", section)
