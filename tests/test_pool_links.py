"""Cross-check pool targets using real offline validation, lab and settlement paths."""
import json
import os
from datetime import datetime, timedelta, timezone

from lab_case import ServiceCase
from paper_fixture import paper_fixture
from validation_fixture import (
    SAMPLES,
    experiment,
    portfolio,
    single,
    validation_fixture,
)

from equity_agent_lab.backtest import run_backtest
from equity_agent_lab.backtest.data import fingerprint
from equity_agent_lab.providers import read_json
from equity_agent_lab.storage import save_backtest
from equity_agent_lab.workbench.pool_links import options, resolve_link


class PoolLinks(ServiceCase):
    def setUp(self):
        super().setUp()
        mock = validation_fixture()
        mock.__enter__()
        self.addCleanup(mock.__exit__, None, None, None)

    def post(self, path, **body):
        response = self.api.post(path, json=body)
        response.raise_for_status()
        return response.json()

    def enter(self, symbol, strategy_id=None):
        fields = ({"pool": "strategy", "strategy_id": strategy_id, "trigger": "训练条件满足"}
                  if strategy_id else {"pool": "research", "reason": "待复核"})
        item = self.post("/api/pools", symbol=symbol, invalid_if="证据不符", source="本地示例",
                         previous_id=None, authorized=True, **fields)["item"]
        return "/api/pools/" + item["id"]

    def test_selected_stocks_and_training_candidates_across_saved_runs(self):
        record = self.post("/api/validation", **portfolio(), strategies=self.ids, save=True)
        draft = dict(experiment(), strategies=self.ids)
        preview = self.post("/api/lab/preflight", **draft)
        lab = self.post("/api/lab/lock", preflight_id=preview["id"], authorized=True, **draft)
        path = self.enter("600036.SH", self.ids[0])
        self.assertEqual([r["id"] for r in self.api.get(path + "/options").json()], [record["id"]])
        request = {"kind": "lab", "id": lab["id"], "authorized": True}
        self.assertEqual(self.api.post(path + "/links", json=request).status_code, 400)
        self.post("/api/lab/" + lab["id"] + "/run", authorized=True)
        excluded = self.enter("600519.SH")
        self.assertEqual(self.api.get(excluded + "/options").json(), [])
        selected = self.enter("000001.SZ", self.ids[1])
        research = self.enter("600036.SH")
        for target, part in ((path, "仅训练"), (selected, "样本外"), (research, "样本外")):
            refs = self.api.get(target + "/options").json()
            self.assertEqual({r["id"] for r in refs}, {record["id"], lab["id"]})
            for ref in refs:
                self.assertEqual(set(ref), {"kind", "id", "label", "synthetic"})
                self.assertFalse(ref["synthetic"])
                self.assertIn(part, ref["label"])
                if part == "仅训练":
                    self.assertNotIn("样本外", ref["label"])
                body = {"kind": ref["kind"], "id": ref["id"], "authorized": True}
                self.assertEqual(self.api.post(excluded + "/links", json=body).status_code, 400)
                item = self.post(target + "/links", **body)["item"]
                self.assertTrue(any(dict(ref, updated=r["updated"]) == r for r in item["links"]))
            self.assertEqual(self.api.get(target + "/options").json(), [])

    def test_full_strategy_definition_and_record_boundaries(self):
        record = self.post("/api/validation", **single(), strategies=self.ids[:1], save=True)
        spec = self.api.get("/api/strategies").json()[0]
        entry = {"symbol": "600001.SH", "strategy": {k: spec[k] for k in ("id", "name", "version")},
                 "strategy_sha256": fingerprint(spec)}
        key = record["id"]
        at = datetime.now(timezone.utc)
        ref = resolve_link(self.store, entry, "record", key, at)
        self.assertEqual(options(self.store, entry, at), [ref])
        self.assertFalse(ref["synthetic"])
        for changed in (dict(entry, symbol="600036.SH"),
                        dict(entry, strategy_sha256=fingerprint(dict(spec, position_pct=33)))):
            self.assertEqual(options(self.store, changed, at), [])
            with self.assertRaises(ValueError):
                resolve_link(self.store, changed, "record", key, at)
        for wrong in (key[:8], "../" + key, "f" * 64):
            with self.assertRaises(ValueError):
                resolve_link(self.store, entry, "record", wrong, at)
        path = next((self.root / "data/results").glob("*.json"))
        for changes in [{"end": "2099-01-01"}, {"source": "unknown"}, {"input_sha256": "0" * 64}]:
            path.write_text(json.dumps(dict(record["summary"], **changes)))
            self.assertEqual(options(self.store, entry, datetime.now(timezone.utc)), [])
        path.write_text(json.dumps(record["summary"]))
        future = (at + timedelta(days=1)).timestamp()
        os.utime(path, (future, future))
        with self.assertRaises(ValueError):
            resolve_link(self.store, entry, "record", key, at)

    def test_cli_records_cannot_impersonate_an_observed_version_or_copy_private_labels(self):
        spec = self.api.get("/api/strategies").json()[0]
        observed = self.enter("600001.SH", spec.pop("id"))
        research = self.enter("600001.SH")
        sample = dict(read_json(SAMPLES / "backtest.json"), source="tencent")
        directory = self.root / "data/results"
        other = run_backtest(dict(spec, position_pct=33), sample)
        private = run_backtest(dict(spec, name="sk-" + "private-fixture"), sample)
        legacy = run_backtest(spec, dict(sample, source="synthetic"))
        for result in (other, private, legacy):
            save_backtest(result, directory)
        self.assertEqual(self.api.get(observed + "/options").json(), [])
        ref, = self.api.get(research + "/options").json()
        self.assertEqual(ref["id"], other["run_sha256"])
        for target, result in ((observed, other), (research, private), (research, legacy)):
            body = {"kind": "record", "id": result["run_sha256"], "authorized": True}
            response = self.api.post(target + "/links", json=body)
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("private-fixture", response.text)
        self.assertEqual(self.store.all("pool_links"), [])

    def test_paper_binding_no_catchup_or_dynamic_values_in_links(self):
        with paper_fixture():
            account = self.post("/api/paper", symbol="600001.SH", strategy_id=self.ids[1])
            key = account["id"]
            target = self.enter(account["symbol"])
            observed = self.enter(account["symbol"], self.ids[1])
            wrong = self.enter(account["symbol"], self.ids[0])
            body = {"kind": "paper", "id": key, "authorized": True}
            self.assertEqual(self.api.post(wrong + "/links", json=body).status_code, 400)
            linked = self.post(target + "/links", **body)["item"]
            self.assertIn("未结算", linked["links"][0]["label"])
            self.assertEqual(self.store.get("paper", key), account)
            settled = self.post("/api/paper/" + key + "/advance")
            self.assertEqual(self.api.get(target).json(), linked)
            before = datetime.fromisoformat(account["updated"])
            entry = {"symbol": account["symbol"], "strategy": None}
            self.assertEqual(options(self.store, entry, before), [])
            link = self.post(observed + "/links", **body)["item"]["links"][0]
            self.assertFalse(link["synthetic"])
            self.assertIn(settled["as_of"], link["label"])
            self.assertEqual(set(link), {"id", "kind", "label", "updated", "synthetic"})
            self.assertNotIn(str(settled["equity"]), str(link))
            self.assertEqual(self.store.get("paper", key), settled)
        self.store.put("paper", key, dict(settled, strategy_sha256="0" * 64), rev=settled["rev"])
        with self.assertRaises(ValueError):
            resolve_link(self.store, entry, "paper", key, datetime.now(timezone.utc))
