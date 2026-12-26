from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab import market
from equity_agent_lab.workbench.watch import get_watch


class WatchTests(ServiceCase):
    def setUp(self):
        super().setUp()
        network = patch.object(market.common, "urlopen", side_effect=AssertionError("offline"))
        network.start()
        self.addCleanup(network.stop)
        self.definition = {"reason": "收入结构变化", "metrics": ["price", "change_pct"], "invalid_if": "销量下降"}
        self.body = dict(self.definition, symbol="sh600001")
        self.entry = {"date": "2025-01-17", "note": "查阅公告", "source": "合成公告 001 第 2 页"}
        self.row = self.api.post("/api/watch", json=self.body).json()
        self.key = self.row["id"]
        self.path = "/api/watch/" + self.key
        self.quote = {"kind": "quote", "symbol": "600001.SH", "source": "tencent",
                      "fetched_at": "2025-01-17T15:32:00+08:00", "freshness": "last_session",
                      "warnings": ["合成快照"], "data": {"quote_time": "2025-01-17T15:00:00+08:00",
                          "price": 12.34, "change_pct": -1.23, "high": 13, "low": 11, "volume_lots": 99,
                          "name": "非选取字段", "private": "unselected"}}

    def test_canonical_uniqueness_and_validation(self):
        self.assertEqual(self.row["symbol"], "600001.SH")
        self.assertRegex(self.key, "^[0-9a-f]{64}$")
        self.assertEqual(set(self.row), {"id", "rev", "symbol", "reason", "metrics",
                                         "invalid_if", "events", "updated"})
        self.assertEqual(self.api.post("/api/watch", json=dict(self.body, symbol="600001")).status_code, 409)
        for override in ({"metrics": []}, {"metrics": ["open"]}, {"metrics": ["price", "price"]},
                         {"reason": "  "}, {"invalid_if": ""}, {"events": []}):
            with self.subTest(change=override):
                self.assertEqual(self.api.post("/api/watch", json={**self.body, **override}).status_code, 422)
        self.assertEqual(self.api.get("/api/watch").json(), [self.row])

    def test_events_are_sorted_and_invalid_entries_do_not_advance_the_revision(self):
        path = self.path + "/events"
        for change in ({"date": "2025-02-30"}, {"date": "2999-01-01"}, {"source": " "},
                       {"note": ""}, {"rev": True}, {"rev": "1"}, {"symbol": "000001"}):
            with self.subTest(change=change):
                response = self.api.post(path, json={**self.entry, "rev": 1, **change})
                self.assertIn(response.status_code, (400, 422))
        older = dict(self.entry, date="2025-01-06")
        self.api.post(path, json=dict(older, rev=1)).raise_for_status()
        row = self.api.post(path, json=dict(self.entry, rev=2)).json()
        self.assertEqual(row["events"], [self.entry, older])
        update = dict(self.definition, rev=3, reason="关注新公告", metrics=["high", "low", "volume_lots"])
        changed = self.api.post(self.path + "/update", json=update).json()
        self.assertEqual(changed["events"], row["events"])
        self.assertEqual((changed["rev"], changed["reason"]), (4, "关注新公告"))
        self.assertEqual(self.api.post(self.path + "/update", json=update).status_code, 409)
        with patch.object(market, "get_quote", return_value=self.quote):
            self.assertEqual(self.api.get(self.path + "/quote").json()["values"],
                             {"high": 13, "low": 11, "volume_lots": 99})

    def test_delete_removes_content_and_old_revisions_cannot_write_to_new_item(self):
        self.api.post(self.path + "/events", json=dict(self.entry, rev=1)).raise_for_status()
        self.assertEqual(self.api.post(self.path + "/delete", json={"rev": 1}).status_code, 409)
        self.api.post(self.path + "/delete", json={"rev": 2}).raise_for_status()
        self.assertEqual(self.api.get("/api/watch").json(), [])
        tombstone = self.store.get("watch", self.key)
        self.assertEqual(set(tombstone), {"id", "rev", "updated", "deleted"})
        with self.assertRaises(ValueError):
            get_watch(self.store, self.key)
        with patch.object(market, "get_quote") as lookup:
            self.assertEqual(self.api.get(self.path + "/quote").status_code, 400)
            lookup.assert_not_called()
        new = self.api.post("/api/watch", json=dict(self.body, symbol="600001.SH")).json()
        self.assertEqual((new["id"], new["rev"], new["events"]), (self.key, 4, []))
        for action, fields in (("events", self.entry), ("update", self.definition), ("delete", {})):
            stale = self.api.post(self.path + "/" + action, json=dict(fields, rev=2))
            self.assertEqual(stale.status_code, 409)
        self.assertEqual(get_watch(self.store, self.key), new)

    def test_quotes_show_only_requested_values_and_never_touch_storage(self):
        before = self.store.path.read_bytes()
        with patch.object(market, "get_quote", return_value=self.quote) as fetch:
            result = self.api.get(self.path + "/quote")
            fetch.assert_called_once_with("600001.SH")
        self.assertEqual(result.json(), {"source": "tencent", "freshness": "last_session",
                         "values": {"price": 12.34, "change_pct": -1.23}, "warnings": ["合成快照"],
                         "quote_time": "2025-01-17T15:00:00+08:00", "fetched_at": "2025-01-17T15:32:00+08:00"})
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_bad_snapshot_or_outage_cannot_remove_notes_or_disclose_raw_data(self):
        for change in ({"symbol": "000001.SZ"}, {"freshness": "stale"}, {"warnings": "unselected"},
                       {"data": {}}, {"fetched_at": "invalid"},
                       {"data": dict(self.quote["data"], price=float("nan"))}):
            with self.subTest(change=change), patch.object(market, "get_quote", return_value={**self.quote, **change}):
                result = self.api.get(self.path + "/quote")
                self.assertEqual(result.status_code, 400)
                self.assertNotIn("unselected", result.text)
        with patch.object(market, "get_quote", side_effect=market.DataError("unselected")):
            result = self.api.get(self.path + "/quote")
            self.assertEqual(result.status_code, 400)
            self.assertNotIn("unselected", result.text)
            self.assertEqual(self.api.get("/api/watch").json(), [self.row])

    def test_quote_is_discarded_if_selection_changes_during_fetch(self):
        def fetch(code):
            self.store.put("watch", self.key, dict(self.row, metrics=["high"]), rev=1)
            return self.quote

        with patch.object(market, "get_quote", side_effect=fetch):
            self.assertEqual(self.api.get(self.path + "/quote").status_code, 409)
