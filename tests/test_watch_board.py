"""M41. The watch board and its two independent snapshots never store provider data."""
from datetime import datetime, timedelta
from unittest.mock import patch

from lab_case import ServiceCase
from test_stock_research import fixture_quote, fixture_reports
from equity_agent_lab import market
from equity_agent_lab.workbench import watch


class BoardTests(ServiceCase):
    def setUp(self):
        super().setUp()
        offline = patch.object(market.common, "urlopen", side_effect=AssertionError("offline"))
        offline.start()
        self.addCleanup(offline.stop)
        self.item = self.quick("600001", ["价值", "成长"])
        self.path = "/api/watch/" + self.item["id"]

    def quick(self, symbol, groups=None):
        body = {"symbol": symbol}
        if groups is not None:
            body["groups"] = groups
        response = self.api.post("/api/watch/quick", json=body)
        response.raise_for_status()
        return response.json()

    def test_groups_and_versions(self):
        row = self.quick("000001")
        self.assertEqual(watch.group_members(self.store, "未分组"), ["000001.SZ"])
        self.assertEqual(watch.group_members(self.store, "全部"), ["000001.SZ", "600001.SH"])
        for group in ("价值", "成长"):
            self.assertEqual(watch.group_members(self.store, group), ["600001.SH"])
        self.assertEqual(row["reason"], "")
        self.assertEqual(row["invalid_if"], "")
        for groups in (["价值", " 价值 "], [""], ["未分组"], ["test,extra"]):
            self.assertEqual(self.api.post(self.path + "/groups", json=dict(rev=1, groups=groups)).status_code, 422)
        body = dict(rev=1, groups=["新组"])
        self.assertEqual(self.api.post(self.path + "/groups", json=body).json()["rev"], 2)
        self.assertEqual(self.api.post(self.path + "/groups", json=body).status_code, 409)
        self.assertEqual(self.api.post("/api/watch/quick", json={"symbol":"600001.SH"}).status_code, 409)
        self.api.post(self.path + "/delete", json={"rev": 2}).raise_for_status()
        with self.assertRaises(ValueError):
            watch.group_members(self.store, "新组")

    def test_exact_name_only(self):
        with patch.object(watch, "lookup", return_value=[dict(name="示例公司", symbol="600002.SH")]):
            self.assertEqual(self.quick("示例公司")["symbol"], "600002.SH")
            self.assertEqual(self.api.post("/api/watch/quick", json={"symbol":"示例"}).status_code, 400)

    def test_partial_rank_deduplicated_and_restricted_to_one_day_and_source_type(self):
        for i in range(2, 9):
            self.quick("60000" + str(i))
        def provider(symbol):
            index = int(symbol[5])
            if index == 8:
                raise market.DataError("private")
            quote = dict(fixture_quote(), kind="quote", symbol=symbol)
            quote["data"].update(high=12, low=10, volume_lots=10, change_pct=index)
            if index == 6:
                quote["data"]["quote_time"] = quote["reference_at"] = "2025-01-16T15:00:00+08:00"
            elif index == 7:
                quote["source"] = "synthetic"
            return quote

        before = self.store.path.read_bytes()
        with patch.object(market, "get_quote", side_effect=provider):
            board = self.api.get("/api/watch/board").json()
        self.assertEqual(board["as_of"], "2025-01-17")
        self.assertEqual([r["quote"]["change_pct"] for r in board["leaders"]], [5, 4, 3])
        self.assertEqual(sum(not r["quote"] for r in board["rows"]), 3)
        self.assertNotIn("private", str(board))
        self.assertEqual(before, self.store.path.read_bytes())

    def test_large_revenue_is_not_mistaken_for_raw_market_rows(self):
        row = dict(fixture_reports()["annuals"][0], revenue=127621723000, net_profit_parent=60500000000)
        info = dict(fixture_reports(), current=row, yoy={}, warnings=[], gaps=[], source="eastmoney")
        with patch.object(market, "get_quote", return_value=fixture_quote()), \
                patch.object(watch.stock_research.disclosures, "financials", return_value=info):
            response = self.api.post("/api/analysis", json=dict(
                symbol="600001.SH", kind="fundamental", request_id="large"))
            response.raise_for_status()
            self.assertIn("127621723000.00 元", response.json()["excerpt"])

    def test_independent_snapshot_data_and_missing_days(self):
        before = self.store.path.read_bytes()
        row = fixture_reports()["annuals"][0]
        info = dict(fixture_reports(), current=row, yoy={}, warnings=[], gaps=[], source="eastmoney")
        with patch.object(market, "get_quote", return_value=fixture_quote()), \
                patch.object(watch.stock_research.disclosures, "financials", return_value=info):
            data = self.api.get(self.path + "/snapshot?kind=fundamental").json()
            self.assertIn("5.50 倍", str(data))
            self.assertEqual(data["as_of"], "2025-01-15")
        last = datetime.now(market.SHANGHAI).date() - timedelta(days=1)
        bars = [dict(date=str(last - timedelta(days=5-i)), close=10+i, volume_lots=100) for i in range(6)]
        feed = dict(symbol="600001.SH", currency="CNY", adjustment="none", source="tencent",
                    missing_dates=[], data=bars, warnings=[])
        with patch.object(market, "get_history", return_value=feed):
            path = self.path + "/snapshot?kind=technical"
            data = self.api.get(path).json()
            values = {i["label"]:i["value"] for i in data["values"]}
            self.assertEqual(values["MA5"], "13.00 元")
            self.assertEqual(values["成交量 / 前五日均量"], "1.00 倍")
            self.assertNotIn("MA20", values)
            feed["missing_dates"].append(str(last))
            self.assertEqual(self.api.get(path).status_code, 400)
        self.assertEqual(before, self.store.path.read_bytes())
