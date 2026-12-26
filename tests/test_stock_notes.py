from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab.workbench import models, runtime, watch


class AnalysisTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.body = {"request_id": "t", "symbol": "600519", "kind": "both"}
        self.fixture = {"as_of": "2025-01-17", "source": "synthetic",
                        "values": [{"label": "MA20", "value": "3 元"}], "warnings": []}

    def test_capture_and_link(self):
        with patch("equity_agent_lab.workbench.watch.snapshot", return_value=self.fixture) as snap:
            report = self.api.post("/api/analysis", json=self.body).json()
            self.assertEqual(self.api.post("/api/analysis", json=self.body).json(), report)
            self.assertEqual(snap.call_count, 2)
            self.assertIn(report["summary"], report["excerpt"])
        body = {"report_id": report["id"], "condition": "站上均线", "due_on": "2099-01-01"}
        for _ in range(2):
            self.api.post("/api/analysis/observe", json=body).raise_for_status()
        self.assertEqual(len(self.api.get("/api/calendar?scope=stock").json()["items"]), 1)
        self.assertEqual(len(self.api.get("/api/calendar?scope=research").json()["items"]), 0)
        self.api.post("/api/reports/"+report["id"]+"/status", json={"deleted": True}).raise_for_status()
        self.assertEqual(self.api.post("/api/analysis/observe", json=body).status_code, 409)
        self.assertEqual(len(self.api.get("/api/calendar").json()["items"]), 1)

    def test_approved_agent_and_revision_are_required_before_fetching(self):
        catalog = self.app.state.chat.catalog
        for name in ("main", "stock"):
            catalog._register(models.FileModel(provider="offline", model=name), "file")
        main, stock = catalog.routes
        catalog.defaults.update({"investment-assistant": main, "equity-research": stock})
        body = dict(self.body, authorized=True)
        with patch.object(watch, "snapshot") as fetch:
            for override in ({}, {"model_id": main, "model_rev": catalog.rev},
                             {"model_id": stock, "model_rev": catalog.rev + 1}):
                response = self.api.post("/api/analysis", json=dict(body, **override))
                self.assertEqual(response.status_code, 409)
            catalog.routes.pop(stock)
            response = self.api.post("/api/analysis", json=dict(body, model_id=stock, model_rev=catalog.rev))
            self.assertEqual(response.status_code, 409)
            fetch.assert_not_called()
        self.assertFalse(self.store.all("turns"))

    def test_model_switch_during_snapshot_cannot_redirect_material(self):
        catalog = self.app.state.chat.catalog
        for name in ("original", "other"):
            catalog._register(models.FileModel(provider=name, model=name), "file")
        original, other = catalog.routes
        catalog.defaults["investment-assistant"] = original
        started, release = Event(), Event()
        calls = []

        def wait(*args):
            started.set()
            self.assertTrue(release.wait(5))
            return self.fixture

        async def respond(prompt, resume, emit, approve, *, route, **kwargs):
            calls.append(route[:2])
            emit("delta", "样本指标变化")

        body = dict(self.body, authorized=True, kind="technical", model_id=original, model_rev=catalog.rev)
        with patch.object(watch, "snapshot", side_effect=wait) as fetch, \
                patch.object(runtime, "run", respond), ThreadPoolExecutor(1) as pool:
            request = pool.submit(self.api.post, "/api/analysis", json=body)
            try:
                self.assertTrue(started.wait(2))
                defaults = {**catalog.defaults, "equity-research": other}
                self.api.post("/api/models/defaults", json={"defaults": defaults, "rev": catalog.rev}).raise_for_status()
            finally:
                release.set()
            result = request.result().raise_for_status().json()
            self.assertEqual(self.api.post("/api/analysis", json=body).json(), result)
            self.assertEqual(fetch.call_count, 1)
        self.assertEqual(calls, [("original", "original")])
        self.assertEqual(len(self.store.all("usage")), 1)

    def test_partial_and_missing_data(self):
        with patch("equity_agent_lab.workbench.watch.snapshot", side_effect=[self.fixture, ValueError()]):
            self.assertIn("数据暂缺", self.api.post("/api/analysis", json=self.body).json()["summary"])
        with patch("equity_agent_lab.workbench.watch.snapshot", side_effect=ValueError()):
            self.assertEqual(self.api.post("/api/analysis", json=dict(self.body,request_id="a")).status_code,400)
        self.assertEqual(len(self.store.all("reports")),1)
