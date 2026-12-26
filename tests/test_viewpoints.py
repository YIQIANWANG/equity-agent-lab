import time
from datetime import datetime, timedelta
from unittest.mock import patch

from lab_case import ServiceCase
from equity_agent_lab.market import SHANGHAI
from equity_agent_lab.workbench import models, reports, viewpoints


class ViewpointTests(ServiceCase):
    def setUp(self):
        super().setUp()
        catalog = self.app.state.chat.catalog
        catalog._register(models.FileModel(provider="synthetic", model="review"), "file")
        catalog.defaults["investment-assistant"] = next(iter(catalog.routes))
        doc = reports.create_document(self.store, request_id="demo", title="测试样例",
                                      excerpt="营业收入同比增加", summary="收入增长", source="样例",
                                      evidence_date="2025-01-01", symbol="600519.SH")
        self.body = dict(report_id=doc["id"], request_id="demo", authorized=True, symbol="600519.SH")
        self.now = datetime(2025, 2, 1, 16, tzinfo=SHANGHAI)
        patcher = patch.object(viewpoints, "clock", return_value=self.now)
        patcher.start()
        self.addCleanup(patcher.stop)

    def finish(self):
        for _ in range(100):
            item = self.api.get("/api/viewpoints").json()[0]
            if item["status"] != "running":
                return item
            time.sleep(.01)
        self.fail("评审超时")

    def test_viewpoint_sources_keep_original_time_and_omit_content(self):
        key = self.body["report_id"]
        doc = self.store.get("reports", key)
        expected = {field: doc[field] for field in ("id", "title", "version", "updated", "symbol")}
        for deleted in (False, True, False):
            self.api.post(f"/api/reports/{key}/status", json={"deleted": deleted}).raise_for_status()
            sources = self.api.get("/api/viewpoints/sources").json()
            self.assertEqual(sources, [dict(expected, deleted=deleted)])

    def test_review_retry_close(self):
        run = "/api/viewpoints"
        for change in (dict(authorized=False), dict(symbol="000001")):
            self.assertGreaterEqual(self.api.post(run, json=dict(self.body, **change)).status_code, 400)
        self.assertEqual(self.store.all("viewpoints"), [])
        result = dict(rule=dict(kind="ma", period=20, direction="up", trigger_by="2025-02-09", horizon=2))
        with patch.object(viewpoints.opinions, "review", side_effect=[ValueError(), result]) as panel:
            self.api.post(run, json=self.body).raise_for_status()
            first = self.finish()
            self.assertEqual(first["status"], "failed")
            self.assertFalse(self.store.all("deadlines"))
            path = run + "/" + first["id"]
            self.api.post(path + "/retry", json=dict(authorized=True)).raise_for_status()
            ready = self.finish()
            self.assertEqual(ready["status"], "ready")
            self.assertEqual(self.api.post(run, json=self.body).json(), ready)
            self.assertEqual(panel.await_count, 2)
        self.assertEqual(len(self.store.all("deadlines")), 1)
        closed = dict(done=True, due_on="2025-02-09", status="到期未触发", reason="完整核验")
        with patch.object(viewpoints.verdict, "evaluate", return_value=closed) as calc:
            self.api.portal.call(self.app.state.viewpoints.tick, self.now)
            self.assertEqual(calc.call_count, 0)
            self.api.portal.call(self.app.state.viewpoints.tick, self.now + timedelta(days=9))
            self.assertTrue(self.api.post(path + "/check", json={}).json()["verdict"]["done"])
            self.assertEqual(calc.call_count, 1)
        self.assertEqual([r["done"] for r in self.store.all("deadlines")], [True])
