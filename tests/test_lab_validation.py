import json
from unittest.mock import patch

from lab_case import ServiceCase
from validation_fixture import SAMPLES, portfolio, single, validation_fixture

from equity_agent_lab import market
from equity_agent_lab.backtest.data import fingerprint
from equity_agent_lab.periodic import run_job
from equity_agent_lab.providers import read_json


class Experiments(ServiceCase):
    @validation_fixture()
    def test_single_preview_and_online(self):
        data = dict(single(), strategies=self.ids[-1:])
        preview = self.api.post("/api/validation", json=data).json()
        row = preview["traces"][0]
        self.assertEqual(row["curve"][-1]["nav"], 1.037972)
        self.assertEqual(row["orders"][0]["date"], "2025-01-10")
        self.assertFalse((self.root / "data/results").exists())
        self.assertEqual(self.store.all("charts"), [])
        self.assertEqual(preview["summary"]["source"], "tencent")
        with patch.object(market, "get_history", wraps=market.get_history) as source:
            reply = self.api.post("/api/validation", json=dict(data, save=True)).json()
            source.assert_called_once_with("600001.SH", "2025-01-06", "2025-01-17")
            self.assertEqual(reply["id"], preview["id"])

    def test_sample_route_removed_and_online_mode_never_falls_back(self):
        data = dict(single(), strategies=self.ids[-1:], save=True)
        with patch.object(market, "get_history") as source:
            old = self.api.post("/api/validation/sample", json={"mode": "single", "strategy_id": self.ids[-1]})
            self.assertIn(old.status_code, (404, 405))
            self.assertEqual(self.api.post("/api/validation", json=dict(data, source="sample")).status_code, 422)
            source.assert_not_called()
            source.return_value = read_json(SAMPLES / "backtest.json")
            self.assertEqual(self.api.post("/api/validation", json=data).status_code, 400)
            source.side_effect = market.DataError("offline")
            self.assertGreaterEqual(self.api.post("/api/validation", json=data).status_code, 400)
        self.assertFalse((self.root / "data/results").exists())
        self.assertEqual(self.store.all("charts"), [])

    def test_offline_chart_cannot_be_reopened_by_id(self):
        old = run_job(SAMPLES / "jobs/holdout.json", directory=self.root / "data/results")
        key = old["run_sha256"]
        traces = [{"phase": "training", "curve": []}]
        self.store.put("charts", key, {"traces": traces, "digest": fingerprint([key, traces])})
        self.assertEqual(self.api.get("/api/validation/" + key).status_code, 400)

    @validation_fixture()
    def test_template_does_not_invent_historical_membership(self):
        plan = self.api.get("/api/validation/plan").json()
        self.assertEqual(plan["universe"]["members"], [{"symbol": "", "since": ""}])
        self.assertFalse(plan["universe"]["source"])
        self.assertFalse(plan["as_of"])
        body = dict(portfolio(), plan=plan, strategies=self.ids)
        with patch.object(market, "get_history", side_effect=AssertionError("incomplete plan")):
            self.assertEqual(self.api.post("/api/validation", json=body).status_code, 400)
        reference = portfolio()["plan"]
        plan.update(as_of=reference["as_of"], history_start=reference["history_start"])
        members = reference["universe"]
        plan["universe"].update(source=members["source"], known_on=members["known_on"],
                                members=members["members"][:1])
        self.api.post("/api/validation", json=body).raise_for_status()

    @validation_fixture()
    def test_combined_saved_and_reopened(self):
        data = dict(portfolio(), strategies=self.ids, save=True)
        result = self.api.post("/api/validation", json=data).json()
        self.assertEqual(self.api.post("/api/validation", json=data).json(), result)
        self.assertEqual(result["summary"]["out_of_sample"]["benchmark_source"], "csindex")
        self.assertEqual(result["summary"]["training"]["winner"],
                         run_job(SAMPLES / "jobs/holdout.json")["training"]["winner"])
        charts = self.api.get("/api/validation/" + result["id"]).json()["traces"]
        self.assertEqual(charts, result["traces"])
        self.assertEqual([x["phase"] for x in charts], ["training","training","out_of_sample"])
        self.assertEqual(charts[-1]["excess_return_pp"], 2.434998)
        self.assertEqual(charts[-1]["curve"][-1]["benchmark"], .98019802)
        self.assertEqual(len(self.store.all("charts")), 1)
        saved = json.dumps([self.store.all("charts"), result["summary"]])
        for field in ('"histories"', '"volume_lots"', '"close"', '"open"', '"equity_curve"'):
            self.assertNotIn(field, saved)

    def test_rejects_ambiguous_or_wrong_inputs(self):
        data = dict(single(), strategies=self.ids)
        self.assertEqual(self.api.post("/api/validation", json=data).status_code, 400)
        for extra in ({"save":"true"}, {"history":[]}, {"strategies":[]}):
            self.assertEqual(self.api.post("/api/validation", json={**data, **extra}).status_code, 422)
