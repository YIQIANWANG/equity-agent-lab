from unittest.mock import patch

from lab_case import ServiceCase


class AnalysisTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.body = dict(request_id="t", symbol="600519", kind="both")
        self.fixture = dict(as_of="2025-01-17", source="synthetic",
                            values=[dict(label="MA20", value="3 元")], warnings=[])

    def test_capture_and_link(self):
        with patch("equity_agent_lab.workbench.watch.snapshot", return_value=self.fixture) as snap:
            report = self.api.post("/api/analysis", json=self.body).json()
            self.assertEqual(self.api.post("/api/analysis", json=self.body).json(), report)
            self.assertEqual(snap.call_count, 2)
            self.assertIn(report["summary"], report["excerpt"])
        body = dict(report_id=report["id"], condition="站上均线", due_on="2099-01-01")
        for _ in range(2):
            self.api.post("/api/analysis/observe", json=body).raise_for_status()
        self.assertEqual(len(self.api.get("/api/calendar?scope=stock").json()["items"]), 1)
        self.assertEqual(len(self.api.get("/api/calendar?scope=research").json()["items"]), 0)
        self.api.post("/api/reports/"+report["id"]+"/status", json={"deleted": True}).raise_for_status()
        self.assertEqual(self.api.post("/api/analysis/observe", json=body).status_code, 409)
        self.assertEqual(len(self.api.get("/api/calendar").json()["items"]), 1)

    def test_partial_and_missing_data(self):
        with patch("equity_agent_lab.workbench.watch.snapshot", side_effect=[self.fixture, ValueError()]):
            self.assertIn("数据暂缺", self.api.post("/api/analysis", json=self.body).json()["summary"])
        with patch("equity_agent_lab.workbench.watch.snapshot", side_effect=ValueError()):
            self.assertEqual(self.api.post("/api/analysis", json=dict(self.body,request_id="a")).status_code,400)
        self.assertEqual(len(self.store.all("reports")),1)
