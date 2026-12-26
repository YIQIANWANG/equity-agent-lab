"""Cross-entry replay of one strategy with a required market index. No live feeds."""
import io
import json
from contextlib import redirect_stdout
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab import market
from equity_agent_lab.__main__ import main
from equity_agent_lab.backtest import run_backtest
from equity_agent_lab.periodic import run_job
from equity_agent_lab.periodic.runner import JobError
from equity_agent_lab.workbench import paper
from equity_agent_lab.workbench.store import Conflict

ROOT = Path(__file__).resolve().parents[1]
WINDOW = {"symbol": "600001.SH", "start": "2025-01-06", "end": "2025-01-17"}


class ComponentInputs(ServiceCase):
    def setUp(self):
        super().setUp()
        self.history = json.loads((ROOT / "tests/fixtures/backtest.json").read_text())
        self.index = json.loads((ROOT / "tests/fixtures/component-index.json").read_text())
        self.config = dict(json.loads((ROOT / "examples/strategies/one-down.json").read_text()),
                           name="index-filter", schema_version=2,
                           universe={"source": "fixture", "known_on": WINDOW["start"], "symbols": ["600001.SH"]},
                           market={"index": "000300.SH", "above_sma": 2}, factors={}, risk={},
                           execution={"timing": "next_open", "on_blocked": "defer"})
        self.key = self.post("strategies", self.config)["id"]
        self.file = self.root / "strategy.json"
        self.file.write_text(json.dumps(self.config))
        guard = patch.object(market.common, "urlopen", side_effect=AssertionError("offline only"))
        guard.start()
        self.addCleanup(guard.stop)

    def post(self, path, body):
        response = self.api.post("/api/" + path, json=body)
        response.raise_for_status()
        return response.json()

    def job(self, online):
        job = {"schema_version": 1, "command": "backtest", "strategy": self.file.name}
        if online:
            job.update(source="online", **WINDOW)
        else:
            job.update(source="offline", data="input.json")
        path = self.root / "run.json"
        path.write_text(json.dumps(job))
        return run_job(path)

    def cli(self, bundle=None):
        args = ["lab", "backtest", "--strategy", str(self.file)]
        if bundle is None:
            args += ["--symbol", WINDOW["symbol"], "--start", WINDOW["start"], "--end", WINDOW["end"]]
        else:
            args.append("--stdin")
        out = io.StringIO()
        with patch("sys.argv", args), patch("sys.stdin", io.StringIO(json.dumps(bundle))), redirect_stdout(out):
            main()
        return json.loads(out.getvalue())

    def test_offline_cli_inputs_never_fetch_and_workbench_rejects_samples(self):
        bundle = dict(self.history, benchmark=self.index)
        expected = self.cli(bundle)["run_sha256"]
        with patch.object(market, "get_benchmark", side_effect=AssertionError("network fallback")):
            source = self.root / "input.json"
            source.write_text(json.dumps(bundle))
            self.assertEqual(self.job(False)["run_sha256"], expected)
            source.write_text(json.dumps(self.history))
            with self.assertRaises(JobError):
                self.job(False)
            sample = {"mode": "single", "source": "sample", "strategies": [self.key], "save": True}
            self.assertEqual(self.api.post("/api/validation", json=sample).status_code, 422)
            self.assertFalse((self.root / "data/results").exists())

    def test_online_single_runs_share_the_index_window_and_hash(self):
        history = dict(self.history, source="tencent")
        index = dict(self.index, source="csindex")
        expected = run_backtest(self.config, history, benchmark=index)["run_sha256"]
        with patch.object(market, "get_history", return_value=history), \
                patch.object(market, "get_benchmark", return_value=index) as fetch:
            self.assertEqual(self.cli()["run_sha256"], expected)
            self.assertEqual(self.job(True)["run_sha256"], expected)
            request = dict(WINDOW, mode="single", source="online", strategies=[self.key])
            self.assertEqual(self.post("validation", request)["id"], expected)
            tool = dict(WINDOW, strategy_id=self.key)
            reply = self.post("research/backtest", tool)["sections"]["backtest"]
            self.assertEqual(reply["run_sha256"], expected)
            self.assertNotIn('"close"', json.dumps(reply))
            self.assertEqual(fetch.call_count, 4)
            for call in fetch.call_args_list:
                self.assertEqual(call.args, ("000300.SH", WINDOW["start"], WINDOW["end"]))
            self.post("validation", dict(request, strategies=self.ids[:1]))
            self.assertEqual(fetch.call_count, 4)
            # A weekend start still uses Monday as the first decision date.
            weekend = dict(request, start="2025-01-04")
            self.assertEqual(self.post("validation", weekend)["id"], expected)
            fetch.side_effect = market.DataError("private-fixture")
            failed = self.post("research/backtest", tool)
            self.assertEqual(failed["status"], "unavailable")
            self.assertNotIn("private-fixture", str(failed))
            self.assertFalse((self.root / "data/results").exists())

    def test_outside_universe_cannot_fetch_or_open_a_paper_account(self):
        with patch.object(market, "get_history") as bars, patch.object(market, "get_benchmark") as index:
            symbol = "000001.SZ"
            body = dict(WINDOW, mode="single", source="online", strategies=[self.key], symbol=symbol)
            self.assertEqual(self.api.post("/api/validation", json=body).status_code, 400)
            with self.assertRaises(ValueError):
                paper.activate(self.store, self.key, symbol)
            with self.assertRaises(ValueError):
                paper.activate(self.store, self.key, WINDOW["symbol"],
                               now=datetime(2025, 1, 5, 16, tzinfo=market.SHANGHAI))
            bars.assert_not_called()
            index.assert_not_called()
            self.assertEqual(self.store.all("paper"), [])

    def test_paper_rehashes_index_prefix_before_advancing(self):
        def clock(day, hour=16):
            return datetime(2025, 1, day, hour, tzinfo=market.SHANGHAI)

        def calendar(start, end):
            days = {date.fromisoformat(row["date"]) for row in self.history["data"]}
            return {day for day in days if start <= day <= end}

        def window(code, start, end, *, sessions):
            self.assertEqual(sessions, calendar(date.fromisoformat(start), date.fromisoformat(end)))
            source = self.index if code == self.index["symbol"] else self.history
            return dict(source, data=[r for r in source["data"] if start <= r["date"] <= end])

        self.history["source"] = "tencent"
        self.index["source"] = "csindex"
        key = paper.activate(self.store, self.key, "sh600001", now=clock(6, 8))["id"]
        with patch.object(market, "trading_days", side_effect=calendar), \
                patch.object(market, "get_history", side_effect=window), \
                patch.object(market, "get_benchmark", side_effect=window):
            with patch.dict(self.index, source="synthetic"), self.assertRaises(ValueError):
                paper.advance(self.store, key, now=clock(6))
            self.assertIsNone(self.store.get("paper", key)["as_of"])
            paper.advance(self.store, key, now=clock(6))
            prior = paper.advance(self.store, key, now=clock(10))
            self.assertEqual(paper.advance(self.store, key, now=clock(10)), prior)
            # Rescaling every level preserves the SMA comparisons, but revises evidence.
            revised = [dict(row, close=row["close"] * 2) for row in self.index["data"]]
            with patch.dict(self.index, data=revised):
                with self.assertRaises(Conflict):
                    paper.advance(self.store, key, now=clock(17))
                self.assertEqual(self.store.get("paper", key), prior)
            final = paper.advance(self.store, key, now=clock(17))
        direct = run_backtest(self.config, self.history, benchmark=self.index)
        self.assertEqual(final["input_sha256"], direct["input_sha256"])
        self.assertEqual(final["orders"], [dict(row, symbol=WINDOW["symbol"]) for row in direct["orders"]])
        self.assertEqual(final["return_pct"], direct["metrics"]["return_pct"])
        self.assertNotIn('"close"', json.dumps(final))
