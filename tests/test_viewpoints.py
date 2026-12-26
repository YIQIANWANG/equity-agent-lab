import asyncio
import time
from datetime import datetime, timedelta
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab.market import SHANGHAI
from equity_agent_lab.workbench import models, reports, viewpoints
from equity_agent_lab.workbench.store import Conflict, Store


class ViewpointTests(ServiceCase):
    def setUp(self):
        super().setUp()
        catalog = self.app.state.chat.catalog
        catalog._register(models.FileModel(provider="synthetic", model="review"), "file")
        catalog.defaults["investment-assistant"] = next(iter(catalog.routes))
        doc = reports.create_document(self.store, request_id="demo", title="测试样例",
                                      excerpt="营业收入同比增加", summary="收入增长", source="样例",
                                      evidence_date="2025-01-01", symbol="600519.SH")
        self.body = {"report_id": doc["id"], "request_id": "demo", "authorized": True, "symbol": "600519.SH"}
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

    def test_retry_failed_twice_replay_is_not_a_new_authorization(self):
        async def invalid(prompt, resume, emit, approve):
            emit("usage", {"input_tokens": 100, "output_tokens": 5})
            emit("delta", "无法通过校验")

        self.app.state.chat.run = invalid
        key = self.api.post("/api/viewpoints", json=self.body).raise_for_status().json()["id"]
        first = self.finish()
        retry = f"/api/viewpoints/{key}/retry"
        grant = {"request_id": "retry-1", "authorized": True, "rev": first["rev"]}
        self.api.post(retry, json=grant).raise_for_status()
        second = self.finish()
        self.assertEqual(second["status"], "failed")
        self.assertEqual(self.api.post(retry, json=grant).raise_for_status().json(), second)
        self.assertEqual(self.api.post(retry, json={"authorized": True}).status_code, 422)
        self.assertEqual(self.api.post(retry, json=dict(grant, request_id="other")).status_code, 409)
        self.assertEqual(self.api.post(retry, json=dict(grant, rev=second["rev"])).status_code, 409)
        self.assertEqual(self.api.post(retry, json=dict(grant, authorized=False)).status_code, 400)
        self.assertEqual(sum(r["input_tokens"] for r in self.store.all("usage")), 200)
        new = dict(grant, request_id="retry-2", rev=second["rev"])
        self.api.post(retry, json=new).raise_for_status()
        self.assertEqual(self.finish()["status"], "failed")
        self.api.post(retry, json=grant).raise_for_status()
        self.assertEqual(sum(r["input_tokens"] for r in self.store.all("usage")), 300)

    def test_concurrent_retry_only_starts_one_panel(self):
        gate = self.api.portal.call(asyncio.Event)

        async def wait(*args, **kwargs):
            await gate.wait()
            raise ValueError

        with patch.object(viewpoints.opinions, "review", side_effect=ValueError):
            self.api.post("/api/viewpoints", json=self.body).raise_for_status()
            failed = self.finish()
        retry = f"/api/viewpoints/{failed['id']}/retry"
        grant = {"request_id": "retry-1", "rev": failed["rev"], "authorized": True}
        with patch.object(viewpoints.opinions, "review", side_effect=wait) as panel:
            try:
                running = self.api.post(retry, json=grant).raise_for_status().json()
                self.assertEqual(self.api.post(retry, json=grant).raise_for_status().json(), running)
                self.assertEqual(self.api.post(retry, json=dict(grant, request_id="other")).status_code, 409)
            finally:
                self.api.portal.call(gate.set)
            self.assertEqual(self.finish()["status"], "failed")
            panel.assert_awaited_once()

    def test_retry_reservation_rolls_back_if_start_fails(self):
        with patch.object(viewpoints.opinions, "review", side_effect=ValueError) as panel:
            self.api.post("/api/viewpoints", json=self.body).raise_for_status()
            failed = self.finish()
            retry = f"/api/viewpoints/{failed['id']}/retry"
            grant = {"request_id": "retry-1", "rev": failed["rev"], "authorized": True}
            put = Store.put

            def fail(tx, kind, *args, **kwargs):
                if kind == "viewpoints":
                    self.assertEqual(len(tx.all("viewpoint_retries")), 1)
                    raise Conflict("模拟写入失败")
                return put(tx, kind, *args, **kwargs)

            with patch.object(Store, "put", fail):
                self.assertEqual(self.api.post(retry, json=grant).status_code, 409)
            self.assertEqual(self.store.all("viewpoint_retries"), [])
            self.assertEqual(self.finish(), failed)
            panel.assert_awaited_once()
            self.api.post(retry, json=grant).raise_for_status()
            self.assertEqual(self.finish()["status"], "failed")
            self.assertEqual(panel.await_count, 2)

    def test_review_retry_close(self):
        run = "/api/viewpoints"
        for change in ({"authorized": False}, {"symbol": "000001"}):
            self.assertGreaterEqual(self.api.post(run, json=dict(self.body, **change)).status_code, 400)
        self.assertEqual(self.store.all("viewpoints"), [])
        result = {"rule": {"kind": "ma", "period": 20, "direction": "up", "trigger_by": "2025-02-09", "horizon": 2}}
        with patch.object(viewpoints.opinions, "review", side_effect=[ValueError(), result]) as panel:
            self.api.post(run, json=self.body).raise_for_status()
            first = self.finish()
            self.assertEqual(first["status"], "failed")
            self.assertFalse(self.store.all("deadlines"))
            path = run + "/" + first["id"]
            grant = {"authorized": True, "request_id": "after-failure", "rev": first["rev"]}
            self.api.post(path + "/retry", json=grant).raise_for_status()
            ready = self.finish()
            self.assertEqual(ready["status"], "ready")
            self.assertEqual(self.api.post(path + "/retry", json=grant).raise_for_status().json(), ready)
            self.assertEqual(self.api.post(run, json=self.body).json(), ready)
            self.assertEqual(panel.await_count, 2)
        self.assertEqual(len(self.store.all("deadlines")), 1)
        closed = {"done": True, "due_on": "2025-02-09", "status": "到期未触发", "reason": "完整核验"}
        with patch.object(viewpoints.verdict, "evaluate", return_value=closed) as calc:
            self.api.portal.call(self.app.state.viewpoints.tick, self.now)
            self.assertEqual(calc.call_count, 0)
            self.api.portal.call(self.app.state.viewpoints.tick, self.now + timedelta(days=9))
            self.assertTrue(self.api.post(path + "/check", json={}).json()["verdict"]["done"])
            self.assertEqual(calc.call_count, 1)
        self.assertEqual([r["done"] for r in self.store.all("deadlines")], [True])
