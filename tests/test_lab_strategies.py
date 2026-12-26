import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from equity_agent_lab.backtest import parse_strategy, run_backtest
from equity_agent_lab.periodic import read_record, run_job
from equity_agent_lab.providers import read_json
from equity_agent_lab.storage import backtest_record, research_record
from equity_agent_lab.workbench.store import Conflict, Store
from equity_agent_lab.workbench.strategies import (
    create_strategy,
    matches,
    strategies,
    strategy,
)

ROOT = Path(__file__).resolve().parents[1]


class StrategyVersions(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = Store(self.root)
        self.one = parse_strategy(read_json(ROOT / "examples/strategies/one-down.json")).to_dict()

    def test_seeds_are_immutable_and_public_fields_are_canonical(self):
        with self.assertRaises(Conflict):
            create_strategy(self.store, dict(self.one, position_pct=80))
        first, third = strategies(self.store)
        self.assertEqual(first, dict(self.one, id=first["id"]))
        self.assertRegex(first["id"], "^[0-9a-f]{64}$")
        self.assertEqual(third["name"], "three-down")
        self.assertNotEqual(first["id"], third["id"])
        first["costs"]["commission_bps"] = 100
        self.assertEqual(strategy(Store(self.root), first["id"]), dict(self.one, id=first["id"]))
        with self.assertRaises(ValueError):
            strategy(self.store, first["id"][:8])

    def test_append_only_sequential_versions_per_name(self):
        first, _ = strategies(self.store)
        for body in (dict(self.one, version=3), dict(self.one, name="新策略", version=2)):
            with self.assertRaises(Conflict):
                create_strategy(self.store, body)
        new = create_strategy(self.store, dict(self.one, name="新策略", initial_cash=10000.0))
        self.assertIs(type(new["initial_cash"]), int)
        updated = create_strategy(self.store, dict(self.one, version=2, exit={"holding_days": 4}))
        self.assertNotEqual(updated["id"], first["id"])
        with self.assertRaises(Conflict):
            create_strategy(self.store, dict(self.one, version=2))
        self.assertEqual(strategy(self.store, first["id"]), first)
        self.assertEqual(strategy(Store(self.root), updated["id"]), updated)
        self.assertEqual(len(strategies(self.store)), 4)

    def test_invalid_m2_and_metadata_are_rejected_before_writing(self):
        for change in ({"version": True}, {"entry": {"expression": "x"}},
                       {"costs": {}}, {"initial_cash": float("nan")}, {"id": "other"},
                       {"rev": 2}, {"name": "../../wrong"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                create_strategy(self.store, {**self.one, **change})
        self.assertEqual(self.store.all("strategies"), [])

    def test_simultaneous_inserts_cannot_fork_the_same_version(self):
        def attempt(percent):
            try:
                return create_strategy(self.store, dict(self.one, version=2, position_pct=percent))
            except Conflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(attempt, (30, 70)))
        winner, = [row for row in results if row]
        self.assertEqual(strategy(self.store, winner["id"]), winner)
        self.assertEqual(len(strategies(self.store)), 3)

    def _verified(self, result):
        digest = result["run_sha256"]
        path = self.root / (result["method"] + "-" + digest + ".json")
        path.write_text(json.dumps(result), encoding="utf-8")
        return read_record(digest, self.root)

    def test_verified_daily_and_holdout_records_require_the_exact_definition(self):
        first, third = strategies(self.store)
        daily = run_backtest(self.one, read_json(ROOT / "tests/fixtures/backtest.json"))
        record = self._verified(backtest_record(daily))
        self.assertTrue(matches(record, first))
        self.assertFalse(matches(record, third))
        holdout = run_job(ROOT / "tests/fixtures/jobs/holdout.json")
        experiment = self._verified(research_record(holdout))
        self.assertEqual(experiment["training"]["winner"]["name"], "three-down")
        self.assertTrue(matches(experiment, third))
        self.assertTrue(matches(experiment, self.one))
        second = create_strategy(self.store, dict(self.one, version=2))
        for result in (experiment, record):
            self.assertFalse(matches(result, second))
            self.assertFalse(matches(result, dict(first, initial_cash=9000)))
            self.assertFalse(matches(result, dict(first, id=third["id"])))
        self.assertFalse(matches(experiment["selection"], first))
        self.assertFalse(matches({"method": "daily-long-v1", "strategy": {"name": "one-down",
                                                                          "version": 1}}, first))
