import json
from pathlib import Path
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab.market.common import DataError
from equity_agent_lab.market.lookup import lookup
from equity_agent_lab.workbench import runtime
from equity_agent_lab.workbench import stock_research as research


def fixture_quote():
    timestamp = "2025-01-17T15:00:02+08:00"
    return {"source": "tencent", "source_times": {"tencent": timestamp, "sina": timestamp},
            "price_check": "matched", "reference_at": "2025-01-17T15:00:00+08:00",
            "symbol": "600001.SH", "currency": "CNY", "session": "post_close", "freshness": "last_session",
            "age_seconds": 123, "fetched_at": "2025-01-17T15:02:05+08:00", "warnings": [],
            "data": {"name": "样本", "price": 11, "change_pct": 3.77, "quote_time": timestamp,
                     "raw": "provider-private"}}


def fixture_reports():
    row = {"period": "2024-12-31", "notice_date": "2025-01-15", "update_date": "2025-01-16", "basic_eps": 2}
    return {"status": "ok", "annual_eps": 2, "annual_period": row["period"], "annuals": [row]}


class ResearchTest(ServiceCase):
    def setUp(self):
        super().setUp()
        self.bars = json.loads((Path(__file__).resolve().parents[1] / "tests/fixtures/backtest.json").read_text())
        self.bars.update(source="tencent", warnings=[])
        self.bars["data"][0]["raw"] = "provider-private"
        self.quote = self.fake(research.market, "get_quote", fixture_quote())
        self.history = self.fake(research.market, "get_history", self.bars)
        self.reports = self.fake(research.disclosures, "financials", fixture_reports())
        for field in ("news", "announcements"):
            self.fake(research.disclosures, field, {"status": "ok", "items": []})

    def fake(self, obj, key, result):
        mock = patch.object(obj, key, return_value=result)
        self.addCleanup(mock.stop)
        return mock.start()

    def query(self, scope, **options):
        body = dict(symbol="600001", scope=scope, **options)
        return self.api.post("/api/research/stock", json=body).json()

    def test_brief_shares_one_index_and_discloses_limits(self):
        from equity_agent_lab.workbench import originals
        index = {"status": "ok", "items": [{"title": str(i)} for i in range(6)], "warnings": []}
        with patch.object(research.disclosures, "announcements", return_value=index) as announced, \
             patch.object(originals, "check", return_value={"status": "partial", "items": []}) as scan:
            response = self.query("brief")
            announced.assert_called_once()
            scan.assert_called_once_with(*announced.call_args.args, index=index)
            self.assertIs(scan.call_args.kwargs["index"], index)
        parts = response["sections"]
        self.assertEqual(set(parts), {"quote","history","financials","valuation","news","announcements","originals"})
        self.assertTrue(parts["announcements"]["truncated"])
        self.assertEqual(len(parts["announcements"]["items"]), 3)
        self.assertEqual(len(index["items"]), 6)
        self.assertNotIn("provider-private", str(response))
        for key in ("start","end","period"):
            res = self.api.post("/api/research/stock", json={
                "symbol":"600001", "scope":"brief", key:"2025-01-01"})
            self.assertGreaterEqual(res.status_code, 400)

    def test_brief_preserves_failures_without_retry(self):
        with patch.object(research.disclosures, "announcements", side_effect=DataError("private")) as fetch:
            data = self.query("brief")
        fetch.assert_called_once()
        self.assertNotIn("private", str(data))
        self.assertEqual(data["sections"]["originals"]["status"], "unavailable")
        self.assertEqual(data["sections"]["quote"]["status"], "ok")

    def test_overview_projects_only_metrics_and_retains_times(self):
        # Freeze the latest completed day for the ten-row M1 fixture.
        from datetime import datetime
        with patch.object(research, "datetime") as clock:
            clock.now.return_value = datetime(2025, 1, 17, 16, tzinfo=research.SHANGHAI)
            result = self.query("overview", start="2025-01-06")
        self.assertEqual(result["status"], "ok")
        parts = result["sections"]
        self.assertEqual(set(parts), {"quote", "history", "financials", "announcements", "news", "valuation"})
        self.assertEqual(parts["quote"]["age_seconds"], 123)
        self.assertIn("快照价格相同", parts["quote"]["price_check"])
        self.assertNotEqual(parts["quote"]["quote_time"], parts["quote"]["fetched_at"])
        self.assertEqual(parts["valuation"]["static_pe"], 5.5)
        trend = parts["history"]
        self.assertEqual(trend["observations"], 10)
        self.assertEqual(trend["ma5"], 10.44)
        self.assertIsNone(trend["ma20"])
        self.assertAlmostEqual(trend["max_drawdown_pct"], 100 * (10.6 - 9.8) / 10.6, places=5)
        self.assertAlmostEqual(trend["return_pct"], 100 * (11 - 10.6) / 10.6, places=5)
        self.assertNotIn("provider-private", str(result))
        self.assertNotIn("volume_lots", str(result))
        self.assertFalse((self.root / "data/results").exists())
        self.assertNotIn(b"provider-private", (self.root / "data/lab.sqlite3").read_bytes())

    def test_historical_overview_has_no_live_quote_or_pe(self):
        result = self.query("overview", start="2025-01-06", end="2025-01-17")
        self.quote.assert_not_called()
        self.assertEqual(result["sections"]["quote"]["status"], "unavailable")
        self.assertNotIn("valuation", result["sections"])
        self.assertEqual(self.reports.call_args.args[1].isoformat(), "2025-01-17")

    def test_quote_only_and_single_source(self):
        self.quote.return_value["source_times"].pop("sina")
        self.quote.return_value["price_check"] = "single"
        result = self.query("quote")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(list(result["sections"]), ["quote"])
        self.history.assert_not_called()
        self.reports.assert_not_called()

    def test_conflict_and_source_failure_are_isolated(self):
        self.quote.side_effect = DataError("报价冲突 upstream-private")
        self.history.side_effect = OSError("transport-private")
        result = self.query("overview")
        self.assertEqual(result["status"], "partial")
        parts = result["sections"]
        self.assertIn("冲突", str(parts["quote"]))
        self.assertNotIn("static_pe", parts["valuation"])
        self.assertEqual(parts["financials"]["status"], "ok")
        self.assertNotIn("private", str(result))

    def test_nonpositive_missing_late_and_same_day_annual(self):
        for eps in (None, 0, -1):
            self.reports.return_value["annual_eps"] = eps
            self.assertNotIn("static_pe", self.query("valuation")["sections"]["valuation"])
        report = self.reports.return_value = fixture_reports()
        for key in ("notice_date", "update_date"):
            report["annuals"][0][key] = "2025-01-18"
            self.assertNotIn("static_pe", self.query("valuation")["sections"]["valuation"])
            report["annuals"][0][key] = "2025-01-17"
            self.assertEqual(self.query("valuation")["sections"]["valuation"]["status"], "partial")

    def test_missing_days_wrong_security_or_fixture_are_not_performance(self):
        for extra in ({"missing_dates": ["2025-01-09"]}, {"symbol": "000001.SZ"},
                      {"source": "synthetic"}, {"adjustment": "forward"}):
            self.history.return_value = dict(self.bars, **extra)
            result = self.query("history", start="2025-01-06", end="2025-01-17")
            self.assertEqual(result["status"], "unavailable")
            self.assertNotIn("return_pct", str(result))

    def test_reject_unbounded_or_unexpected_queries_before_io(self):
        for extra in ({"start": "2010-01-01"}, {"end": "0001-01-01"}, {"end": "9999-12-31"},
                      {"start": ""}, {"period": "2024-12-31"}, {"scope": "news", "start": "2010-01-01"},
                      {"scope": "quote", "end": "2025-01-17"}, {"url": "https://example.invalid"},
                      {"symbol": "600001.SZ"}, {"symbol": "AAPL"}, {"symbol": "000300.SH"},
                      {"scope": "financials", "period": "2023-02-01"}):
            body = {"scope": "overview", "symbol": "600001", **extra}
            self.assertIn(self.api.post("/api/research/stock", json=body).status_code, (400, 422))
        self.history.assert_not_called()
        self.quote.assert_not_called()
        self.reports.assert_not_called()

    def test_absolute_lower_bound_before_provider_or_strategy_lookup(self):
        body = {"symbol": "600001", "start": "1990-12-18", "end": "1990-12-21"}
        with patch.object(research, "strategy", side_effect=AssertionError("unexpected lookup")):
            for scope in ("history", "announcements", "news"):
                response = self.api.post("/api/research/stock", json=dict(body, scope=scope))
                self.assertEqual(response.status_code, 400)
            response = self.api.post("/api/research/backtest", json=dict(body, strategy_id=self.ids[-1]))
            self.assertEqual(response.status_code, 400)
        self.history.assert_not_called()

    def test_end_signal_is_not_silently_lost(self):
        self.bars["data"] = self.bars["data"][:4]
        body = {"symbol": "600001", "start": "2025-01-06", "end": "2025-01-09", "strategy_id": self.ids[-1]}
        report = self.api.post("/api/research/backtest", json=body).json()["sections"]["backtest"]
        self.assertEqual((report["requested_start"], report["requested_end"]), (body["start"], body["end"]))
        self.assertEqual(report["metrics"]["fills"], 0)
        self.assertEqual(report["pending"], {"side": "buy", "signal_date": "2025-01-09"})

    @patch("equity_agent_lab.market.lookup.fetch_json")
    def test_name_keeps_ambiguous_candidates_and_filters_other_securities(self, fetch):
        fetch.return_value = [{"code": "600001", "zwjc": "样本甲", "category": "A股"},
                              {"code": "000002", "zwjc": "样本乙"},
                              {"code": "600003", "zwjc": "样本丙", "category": "基金"},
                              {"code": "000001", "zwjc": "不匹配"}]
        self.assertEqual(len(lookup("样本")), 2)
        self.assertEqual(lookup("600001.SH"), [{"symbol": "600001.SH", "name": "样本甲"}])
        for invalid in ("../凭据", "600001.SZ", "http://url"):
            with self.assertRaises(DataError):
                lookup(invalid)
        self.assertEqual(fetch.call_count, 2)

    def test_verified_tool_receipts_are_bound_to_session_and_call(self):
        events = []
        client = runtime._Client(None, "s", lambda *row: events.append(row), None)

        def report(kind, data, sid="s"):
            client.event({"sessionId": sid, "event": {"type": kind, "data": data}})

        report("tool/call", {"name": "skill", "callId": "a", "arguments": '{"name":"investing-market-data"}'})
        report("tool/result", {"message": {"toolCallId": "a", "content": [{"text": "private"}]}})
        report("tool/call", {"name": "mcp__equity-lab__stock_research", "callId": "b",
                             "arguments": '{"symbol":"600001","scope":"quote"}'})
        payload = json.dumps({"symbol": "600001.SH", "sections": {"quote": {"status": "partial",
                             "private": "sensitive"}, "other": {"status": "private"}}})
        data = {"message": {"toolCallId": "b", "content": [{"type": "text", "text": payload}]}}
        report("tool/result", data, "foreign")
        report("tool/result", data)
        report("tool/result", data)
        self.assertEqual(events[0], ("tool", "已加载 · investing-market-data"))
        self.assertEqual(len(events), 3)
        self.assertEqual(events[-1], ("evidence", {"symbol": "600001.SH", "links": [], "rows": [
            {"label": "行情快照", "state": "partial", "text": "需复核"}]}))

    def test_only_verified_source_locations_are_clickable(self):
        pdf = "https://static.cninfo.com.cn/finalpage/2025-01-05/1234567890.PDF"
        news = "https://finance.eastmoney.com/a/20250105123456.html"
        detail = ("https://www.cninfo.com.cn/new/disclosure/detail?stockCode=600001&announcementId=12"
                  "&orgId=org123&announcementTime=2025-01-05")
        urls = [pdf, detail, detail.replace("600001", "600002"), news,
                "javascript:alert(1)", pdf + "?private=1", "https://example.org/private",
                pdf.replace(".cn/", ".cn.private.example/"), "https://finance.eastmoney.com/a/private"]
        parts = {"announcements": {"status": "partial", "items": [{"url": u} for u in urls]},
                 "news": {"status": "ok", "items": [{"url": news, "title": "private"}, {"url": pdf}]}}
        report = json.dumps({"symbol": "600001.SH", "sections": parts})
        message = {"content": [{"type": "text", "text": report}]}
        self.assertIsNone(runtime._receipt(message, "600002"))
        result = runtime._receipt(message, "600001")
        self.assertEqual(result["links"], [pdf, detail, news])
        self.assertNotIn("private", str(result))
