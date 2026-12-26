"""Exercise the homepage against local synthetic M5 archives, M20 locks and M9 ledgers."""
import json
import os
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from lab_case import ServiceCase
from paper_fixture import paper_fixture
from validation_fixture import (
    SAMPLES,
    experiment,
    portfolio,
    single,
    validation_fixture,
)

from equity_agent_lab import market
from equity_agent_lab.backtest import run_backtest
from equity_agent_lab.backtest.data import fingerprint
from equity_agent_lab.engines import summarize
from equity_agent_lab.periodic import read_record, run_job
from equity_agent_lab.periodic.history import has_offline_inputs
from equity_agent_lab.periodic.runner import JobError
from equity_agent_lab.providers import read_json, read_series
from equity_agent_lab.research import screen
from equity_agent_lab.storage import save, save_backtest, save_research
from equity_agent_lab.workbench import dashboard, paper
from equity_agent_lab.workbench import store as records
from equity_agent_lab.workbench.store import Store


class DashboardResults(ServiceCase):
    def setUp(self):
        super().setUp()
        self.results = self.root / "data/results"
        offline = validation_fixture()
        offline.__enter__()
        self.addCleanup(offline.__exit__, None, None, None)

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
        self.assertFalse((empty.root / "data/results").exists())
        old = self.store.get("strategies", self.ids[0])["definition"]
        latest = self.post("strategies", **dict(old, version=2))
        self.post("strategies", **dict(old, name="sk-" + "private-fixture"))
        index = self.load()
        self.assertEqual(index["version_count"], 3)
        self.assertEqual([v["id"] for v in index["strategies"]], [latest["id"], self.ids[1]])
        self.assertTrue(index["warnings"])
        self.assertNotIn("private-fixture", str(index))

    def test_m5_archive_types_and_safe_failure_cards(self):
        result = self.post("validation", **portfolio(), strategies=self.ids, save=True)["summary"]
        run_job(SAMPLES / "jobs/review.json", directory=self.results)
        save_research(screen(portfolio()["plan"]), self.results)
        with (SAMPLES / "synthetic.json").open() as stream:
            save(summarize(read_series(stream)), self.results)
        with self.assertRaises(JobError):
            run_job(self.root / "private-fixture.json", directory=self.results)
        item = self.post("validation", **single(), strategies=self.ids[1:], save=True)
        index = self.load()
        self.assertEqual(index["warnings"], [])
        self.assertEqual(index["paper"], [])
        history = {card["label"]: card for card in index["history"]}
        self.assertEqual(history["单股回测"]["id"], item["id"])
        self.assertEqual(history["样本外验证"]["id"], result["run_sha256"])
        self.assertIn("沪深300", history["样本外验证"]["detail"])
        self.assertIn("2025-01-20", history["样本外验证"]["detail"])
        self.assertEqual(history["样本外验证"]["return_pct"], .4548)
        self.assertCountEqual([r["label"] for r in index["other"]], ["因子选股", "任务失败"])
        for row in index["history"] + index["other"]:
            self.assertEqual(row["kind"], "record")
            self.assertFalse(row["synthetic"])
            self.assertTrue(read_record(row["id"], self.results))
        for text in ("private-fixture", str(self.root), "orders", "reason", "strategy_sha256", "input_sha256"):
            self.assertNotIn(text, str(index))

    def test_synthetic_provenance_covers_each_market_input(self):
        for row in ({"source": "synthetic"}, {"synthetic": True},
                    {"method": "daily-long-v1", "source": "demo"},
                    {"evidence": {"600001.SH": {"source": "sample"}}},
                    {"training": {"benchmark_source": "csindex", "inputs": {"600001.SH": {"source": "manual"}}}},
                    {"selection": {"sources": {"600001.SH": "synthetic"}}},
                    {"evidence": {"600001.SH": {"source": "tencent", "report_source": "synthetic"}}},
                    {"training": {"benchmark_source": "synthetic"}},
                    {"out_of_sample": {"benchmark_source": "csindex", "inputs": {"600001.SH": {"source": "synthetic"}}}}):
            with self.subTest(row=row):
                self.assertTrue(has_offline_inputs(row))
        self.assertFalse(has_offline_inputs({"evidence": {"600001.SH": {"source": "tencent", "report_source": "eastmoney"}}}))

    def test_only_recognized_daily_sources_reach_the_workbench_from_cli_summaries(self):
        with (SAMPLES / "synthetic.json").open() as stream:
            series = read_series(stream)
        for source in ("sample", "demo", "manual", "eastmoney", "tencent"):
            result = summarize(replace(series, source=source))
            save(result, self.results)
            key = result.input_sha256
            with self.subTest(source=source):
                self.assertEqual(read_record(key, self.results)["source"], source)
                allowed = source in ("eastmoney", "tencent")
                status = self.api.get("/api/records/" + key).status_code
                self.assertEqual(status, 200 if allowed else 400)
                if not allowed:
                    body = {"title": "历史引用", "context": {"kind": "record", "id": key}}
                    self.assertEqual(self.api.post("/api/sessions/preview", json=body).status_code, 400)
        self.assertEqual(self.api.get("/api/records").json()["total"], 2)

    def test_legacy_samples_stay_on_disk_but_are_not_reachable_from_the_workbench(self):
        live = self.post("validation", **single(), strategies=self.ids[1:], save=True)
        archived = run_job(SAMPLES / "jobs/holdout.json", directory=self.results)
        key = archived["run_sha256"]
        self.store.put("charts", key, {"traces": [], "digest": fingerprint([key, []])})
        marked = {"lab": {"preview": {"config": {"source": "sample"}}},
                  "paper": {"source": "synthetic"}, "pool_links": {"synthetic": True},
                  "retrospectives": {"performance": {"synthetic": True}}}
        for kind, row in marked.items():
            self.store.put(kind, key, row)
        before = self.store.path.read_bytes()
        listing = self.api.get("/api/records").json()
        self.assertEqual(listing["total"], 1)
        self.assertEqual([item["id"] for item in listing["records"]], [live["id"]])
        self.assertEqual([item["id"] for item in self.load()["history"]], [live["id"]])
        for path in ("records/" + key, "records/" + key[:8] + "?view=true", "lab/" + key,
                     "validation/" + key, "retrospectives/" + key):
            self.assertEqual(self.api.get("/api/" + path).status_code, 400)
        for kind in ("record", "lab"):
            query = {"title": "历史引用", "context": {"kind": kind, "id": key}}
            self.assertEqual(self.api.post("/api/sessions/preview", json=query).status_code, 400)
        self.assertEqual(self.api.get("/api/paper").json(), [])
        self.assertEqual(self.api.get("/api/lab").json(), [])
        self.assertEqual(self.api.post("/api/paper/" + key + "/advance", json={}).status_code, 400)
        self.assertEqual(self.store.snapshot(*marked), {kind: [] for kind in marked})
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(read_record(key, self.results), archived)

    def test_locked_and_completed_labs_use_primary_holdout_and_exact_binding(self):
        body = dict(experiment(), strategies=self.ids)
        preview = self.post("lab/preflight", **body)
        lock = self.post("lab/lock", **body, preflight_id=preview["id"], authorized=True)
        locked, = self.load()["history"]
        self.assertIn("已锁定", locked["label"])
        self.assertIsNone(locked["return_pct"])
        self.assertEqual(locked["id"], lock["id"])
        self.post("lab/" + lock["id"] + "/run", authorized=True)
        complete, = self.load()["history"]
        self.assertFalse(complete["synthetic"])
        self.assertEqual(complete["kind"], "lab")
        self.assertEqual(complete["id"], lock["id"])
        self.assertEqual(complete["title"], "three-down v1")
        self.assertEqual(complete["return_pct"], .4548)
        self.store.put("lab", lock["id"], dict(lock, digest="0" * 64), rev=2)
        index = self.load()
        self.assertFalse(index["history"])
        self.assertTrue(index["warnings"])

    def test_mixed_data_or_inconsistent_returns_do_not_enter_history(self):
        trial = self.post("validation", **portfolio(), strategies=self.ids, save=True)["summary"]
        test = trial["out_of_sample"]
        next(iter(test["inputs"].values()))["source"] = "synthetic"
        trial["run_sha256"] = fingerprint(["holdout-v1", trial["training"]["frozen_sha256"], test])
        save_research(trial, self.results)
        # The ordinary record fingerprint is valid, but this sample has inconsistent provenance.
        self.assertTrue(read_record(trial["run_sha256"], self.results))
        spec = self.store.get("strategies", self.ids[0])["definition"]
        stock = dict(read_json(SAMPLES / "backtest.json"), source="tencent")
        daily = run_backtest(spec, stock)
        daily["metrics"]["return_pct"] = 75
        save_backtest(daily, self.results)
        index = self.load()
        self.assertTrue(index["warnings"])
        self.assertEqual([item["label"] for item in index["history"]], ["样本外验证"])
        self.assertEqual([fact["return_pct"] for fact in index["history"]], [.4548])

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
        self.assertFalse(account["synthetic"])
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
        stock = dict(read_json(SAMPLES / "backtest.json"), source="tencent")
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
        first = self.post("validation", **single(), strategies=self.ids[:1], save=True)
        second = self.post("validation", **single(), strategies=self.ids[1:], save=True)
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
        stock = dict(read_json(SAMPLES / "backtest.json"), source="tencent")
        for name, changes in [("future", {"end": "2099-01-09"}), ("invalid", {"metrics": {"return_pct": float("nan")}}),
                              ("sk-private-fixture", {})]:
            result = run_backtest(dict(definition, name=name), stock)
            path = save_backtest(result, self.results)
            if changes:
                path.write_text(json.dumps(dict(json.loads(path.read_text()), **changes)))
        self.assertEqual(self.load()["history"], [])
        self.assertTrue(self.load()["warnings"])
