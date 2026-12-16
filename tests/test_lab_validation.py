import json
from pathlib import Path
from unittest.mock import patch

from lab_case import ServiceCase
from equity_agent_lab.periodic import run_job
from equity_agent_lab.providers import read_json


class Experiments(ServiceCase):
    def test_single_preview_and_online(self):
        data = dict(mode="single", source="sample", strategies=self.ids[-1:])
        preview = self.api.post("/api/validation", json=data).json()
        row = preview["traces"][0]
        self.assertEqual(row["curve"][-1]["nav"], 1.037972)
        self.assertEqual(row["orders"][0]["date"], "2025-01-10")
        self.assertFalse((self.root / "results").exists())
        self.assertEqual(self.store.all("charts"), [])
        agent = self.api.post("/api/validation/sample", json={
            "strategy_id": self.ids[-1], "mode": "single"}).json()
        self.assertEqual(agent["id"], preview["id"])
        self.assertFalse(agent["saved"])
        self.assertTrue(agent["summary"]["synthetic"])
        self.assertNotIn("curve", str(agent))
        self.assertEqual(agent["summary"]["metrics"]["return_pct"], 3.7972)
        params = dict(data, symbol="600001.SH", start="2025-01-06", end="2025-01-17")
        self.assertEqual(self.api.post("/api/validation", json=params).status_code, 400)
        with patch("equity_agent_lab.market.get_history", return_value=read_json(Path("examples/backtest.json"))) as source:
            reply = self.api.post("/api/validation", json=dict(params, source="online", save=True)).json()
            source.assert_called_once_with("600001.SH", "2025-01-06", "2025-01-17")
            self.assertEqual(reply["id"], preview["id"])

    def test_combined_saved_and_reopened(self):
        data = dict(mode="portfolio", source="sample", strategies=self.ids, save=True)
        result = self.api.post("/api/validation", json=data).json()
        self.assertEqual(self.api.post("/api/validation", json=data).json(), result)
        self.assertEqual(result["summary"], run_job(Path("examples/jobs/holdout.json")))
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
        data = dict(mode="single", source="sample", strategies=self.ids)
        self.assertEqual(self.api.post("/api/validation", json=data).status_code, 400)
        for extra in ({"save":"true"}, {"history":[]}, {"strategies":[]}):
            self.assertEqual(self.api.post("/api/validation", json={**data, **extra}).status_code, 422)
