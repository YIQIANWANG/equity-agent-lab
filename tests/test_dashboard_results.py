"""Exercise the homepage against local synthetic M5 archives, M20 locks and M9 ledgers."""
import json
import os
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from lab_case import ServiceCase
from paper_fixture import paper_fixture
from equity_agent_lab import market
from equity_agent_lab.backtest import run_backtest
from equity_agent_lab.backtest.data import fingerprint
from equity_agent_lab.engines import summarize
from equity_agent_lab.periodic import read_record, run_job
from equity_agent_lab.periodic.runner import JobError
from equity_agent_lab.providers import read_json, read_series
from equity_agent_lab.research import screen
from equity_agent_lab.storage import save, save_backtest, save_research
from equity_agent_lab.workbench import dashboard, paper, store as records
from equity_agent_lab.workbench.store import Store
from equity_agent_lab.workbench.validation import SAMPLES


class DashboardResults(ServiceCase):
    def setUp(self):
        super().setUp()
        self.results = self.root / "results"
        offline = patch.object(market.common, "urlopen", side_effect=AssertionError("unexpected network"))
        offline.start()
        self.addCleanup(offline.stop)

    def post(self, path, **body):
        response = self.api.post("/api/" + path, json=body)
        response.raise_for_status()
        return response.json()

    def load(self, *, store=None, at=None):
        store = store or self.store
        before = store.path.read_bytes()
        now = (at or datetime.now(market.SHANGHAI)).isoformat()
        with patch.object(store, "get", side_effect=AssertionError("second database view")), \
             patch.object(records, "now", return_value=now):
            cards = dashboard.overview(store)
        self.assertEqual(before, store.path.read_bytes())
        json.dumps(cards, allow_nan=False)
        return cards

    def test_fresh_store_examples_are_read_only_and_versions_are_distinct(self):
        (self.root / "empty").mkdir()
        empty = Store(self.root / "empty")
        index = self.load(store=empty)
        self.assertEqual([v["id"] for v in index["strategies"]], self.ids)
        self.assertEqual(index["version_count"], 2)
        self.assertEqual(self.load(at=datetime(2000, 1, 1, tzinfo=timezone.utc))["strategies"], [])
        self.assertEqual(empty.all("strategies"), [])
        self.assertFalse((empty.root / "results").exists())
        old = self.store.get("strategies", self.ids[0])["definition"]
        latest = self.post("strategies", **dict(old, version=2))
        self.post("strategies", **dict(old, name="sk-" + "private-fixture"))
        index = self.load()
        self.assertEqual(index["version_count"], 3)
        self.assertEqual([v["id"] for v in index["strategies"]], [latest["id"], self.ids[1]])
        self.assertTrue(index["warnings"])
        self.assertNotIn("private-fixture", str(index))

    def test_m5_archive_types_and_safe_failure_cards(self):
        result = run_job(SAMPLES / "jobs/holdout.json", directory=self.results)
        run_job(SAMPLES / "jobs/review.json", directory=self.results)
        save_research(screen(read_json(SAMPLES / "screen.json"), read_json(SAMPLES / "research.json")),
                      self.results)
        with (SAMPLES / "synthetic.json").open() as stream:
            save(summarize(read_series(stream)), self.results)
        with self.assertRaises(JobError):
            run_job(self.root / "private-fixture.json", directory=self.results)
        item = self.post("validation", mode="single", source="sample", strategies=self.ids[1:], save=True)
        index = self.load()
        self.assertEqual(index["warnings"], [])
        self.assertEqual(index["paper"], [])
        history = {card["label"]: card for card in index["history"]}
        self.assertEqual(history["单股回测"]["id"], item["id"])
        self.assertEqual(history["样本外验证"]["id"], result["run_sha256"])
        self.assertIn("沪深300", history["样本外验证"]["detail"])
        self.assertIn("2025-01-20", history["样本外验证"]["detail"])
        self.assertEqual(history["样本外验证"]["return_pct"], .4548)
        self.assertCountEqual([r["label"] for r in index["other"]], ["联合研究", "区间统计", "因子选股", "任务失败"])
        for row in index["history"] + index["other"]:
            self.assertEqual(row["kind"], "record")
            self.assertEqual(row["synthetic"], row["label"] != "任务失败")
            self.assertTrue(read_record(row["id"], self.results))
        for text in ("private-fixture", str(self.root), "orders", "reason", "strategy_sha256", "input_sha256"):
            self.assertNotIn(text, str(index))

    def test_locked_and_completed_labs_use_primary_holdout_and_exact_binding(self):
        body = dict(source="sample", strategies=self.ids, train_end="2025-01-17",
                    end="2025-01-24", benchmark="000300.SH", extra_bps=10)
        preview = self.post("lab/preflight", **body)
        lock = self.post("lab/lock", **body, preflight_id=preview["id"], authorized=True)
        locked, = self.load()["history"]
        self.assertIn("已锁定", locked["label"])
        self.assertIsNone(locked["return_pct"])
        self.assertEqual(locked["id"], lock["id"])
        self.post("lab/" + lock["id"] + "/run", authorized=True)
        complete, = self.load()["history"]
        self.assertTrue(complete["synthetic"])
        self.assertEqual(complete["kind"], "lab")
        self.assertEqual(complete["id"], lock["id"])
        self.assertEqual(complete["title"], "three-down v1")
        self.assertEqual(complete["return_pct"], .4548)
        self.store.put("lab", lock["id"], dict(lock, digest="0" * 64), rev=2)
        index = self.load()
        self.assertFalse(index["history"])
        self.assertTrue(index["warnings"])

    def test_mixed_data_or_inconsistent_returns_do_not_enter_the_brief(self):
        trial = run_job(SAMPLES / "jobs/holdout.json", directory=self.results)
        test = trial["out_of_sample"]
        next(iter(test["inputs"].values()))["source"] = "tencent"
        trial["run_sha256"] = fingerprint(["holdout-v1", trial["training"]["frozen_sha256"], test])
        save_research(trial, self.results)
        # The ordinary record fingerprint is valid, but this sample has inconsistent provenance.
        self.assertTrue(read_record(trial["run_sha256"], self.results))
        spec = self.store.get("strategies", self.ids[0])["definition"]
        stock = read_json(SAMPLES / "backtest.json")
        daily = run_backtest(spec, stock)
        daily["metrics"]["return_pct"] = 75
        save_backtest(daily, self.results)
        index = self.load()
        self.assertTrue(index["warnings"])
        self.assertEqual([item["label"] for item in index["history"]], ["样本外验证"])
        self.assertEqual([fact["return_pct"] for fact in index["brief"]["facts"]], [.4548])

    def test_paper_is_not_history_and_pending_does_not_advance(self):
        with paper_fixture():
            row = self.post("paper", strategy_id=self.ids[1], symbol="600001.SH")
            unpriced, = self.load()["paper"]
            self.assertIsNone(unpriced["return_pct"])
            self.assertIn("未结算", unpriced["detail"])
            settled = self.post("paper/" + row["id"] + "/advance")
        self.assertFalse(self.load()["history"])
        with patch.object(paper, "advance", side_effect=AssertionError("settlement")):
            account, = self.load()["paper"]
        self.assertEqual(account["kind"], "paper")
        self.assertEqual(account["id"], row["id"])
        self.assertEqual(account["return_pct"], 3.7972)
        self.assertTrue(account["synthetic"])
        self.assertIn("2025-01-17", account["detail"])
        self.assertEqual(settled, self.store.get("paper", row["id"]))
        for text in ("curve", "orders", "cash", "equity", "shares", "input_sha256", str(settled["equity"])):
            self.assertNotIn(text, str(account))
        self.store.put("paper", row["id"], dict(settled, return_pct=99), rev=settled["rev"])
        self.assertEqual(self.load()["paper"], [])
        self.assertTrue(self.load()["warnings"])

    def test_zero_return_and_pending_at_close_are_visible_until_next_settlement(self):
        row = paper.activate(self.store, self.ids[0], "600001.SH",
                             now=datetime(2025, 1, 6, 8, tzinfo=market.SHANGHAI))
        stock = read_json(SAMPLES / "backtest.json")
        stock["data"] = stock["data"][:2]
        days = {date.fromisoformat(item["date"]) for item in stock["data"]}
        with patch.object(market, "trading_days", return_value=days), \
             patch.object(market, "get_history", return_value=stock):
            settled = paper.advance(self.store, row["id"], now=datetime(2025, 1, 7, 16, tzinfo=market.SHANGHAI))
        card, = self.load()["paper"]
        self.assertIn("待执行", card["detail"])
        self.assertEqual(card["return_pct"], 0)
        before = datetime.fromisoformat(card["updated"]) - timedelta(microseconds=1)
        self.assertEqual(self.load(at=before)["paper"], [])
        settled["pending"]["signal_date"] = "2099-01-07"
        self.store.put("paper", row["id"], settled, rev=settled["rev"])
        self.assertEqual(self.load()["paper"], [])

    def test_future_ambiguous_corrupt_and_symlinked_records_are_never_exposed(self):
        first = self.post("validation", mode="single", source="sample", strategies=self.ids[:1], save=True)
        second = self.post("validation", mode="single", source="sample", strategies=self.ids[1:], save=True)
        path = self.results / ("daily-long-v1-" + first["id"] + ".json")
        later = (datetime.now(timezone.utc) + timedelta(days=1)).timestamp()
        os.utime(path, (later, later))
        self.assertEqual([c["id"] for c in self.load()["history"]], [second["id"]])
        path.write_text(json.dumps(dict(first["summary"], source="private-fixture")))
        collision = self.results / ("holdout-v1-" + second["id"] + ".json")
        collision.symlink_to(path)
        index = self.load()
        self.assertEqual(index["history"], [])
        self.assertTrue(index["warnings"])
        self.assertNotIn("private-fixture", str(index))
        self.assertNotIn(str(self.results), str(index))
        collision.unlink()
        path.write_text("broken")
        self.assertEqual([c["id"] for c in self.load()["history"]], [second["id"]])
        self.results.rename(self.root / "elsewhere")
        self.results.symlink_to(self.root / "elsewhere")
        self.assertEqual(self.load()["history"], [])
        self.assertTrue(self.load()["warnings"])

    def test_no_future_outputs_or_invalid_floats_cross_the_dashboard_boundary(self):
        definition = self.store.get("strategies", self.ids[0])["definition"]
        stock = read_json(SAMPLES / "backtest.json")
        for name, changes in [("future", {"end": "2099-01-09"}), ("invalid", {"metrics": {"return_pct": float("nan")}}),
                              ("sk-private-fixture", {})]:
            result = run_backtest(dict(definition, name=name), stock)
            path = save_backtest(result, self.results)
            if changes:
                path.write_text(json.dumps(dict(json.loads(path.read_text()), **changes)))
        self.assertEqual(self.load()["history"], [])
        self.assertTrue(self.load()["warnings"])
