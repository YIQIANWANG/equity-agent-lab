import asyncio
from datetime import datetime
from unittest.mock import patch

import minute_fixture
from lab_case import ServiceCase

from equity_agent_lab.market import SHANGHAI
from equity_agent_lab.workbench import minute_feed
from equity_agent_lab.workbench import minute_service as service


def day(hour, minute=0):
    return datetime(2025, 1, 6, hour, minute, tzinfo=SHANGHAI)


class ServiceTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.path = "/api/minute-paper"
        self.api.post("/api/watch/quick", json={"symbol": "600519", "groups": ["分组"]}).raise_for_status()
        strategy = self.api.get("/api/minute-strategies").json()[0]
        self.body = {"group": "分组", "confirmed_symbols": ["600519.SH"], "strategy_id": strategy["id"], "cash": 1000000,
                     "request_id": "run", "authorized": True}
        self.mock = patch.object(service, "clock", return_value=day(9))
        self.time = self.mock.start()
        self.addCleanup(self.mock.stop)

    def test_confirmed_members_rechecked_on_creation_but_frozen_on_replay(self):
        routine = {"request_id": "job", "group": "分组", "confirmed_symbols": ["600519.SH"],
                   "frequency": "hourly", "action": "refresh"}
        paths = ((self.path, self.body), ("/api/routines", routine))
        for path, body in paths:
            self.assertEqual(self.api.post(path, json=body).json()["symbols"], ["600519.SH"])
        row = self.store.all("watch")[0]
        self.store.put("watch", row["id"], dict(row, groups=[]), row["rev"])
        for path, body in paths:
            self.assertEqual(self.api.post(path, json=dict(body, request_id="empty")).status_code, 409)
        self.api.post("/api/watch/quick", json={"symbol": "000001", "groups": ["分组"]}).raise_for_status()
        for path, body in paths:
            # Replaying the original request must never switch the frozen list.
            self.assertEqual(self.api.post(path, json=body).json()["symbols"], ["600519.SH"])
            modified = dict(body, confirmed_symbols=["000001.SZ"])
            self.assertEqual(self.api.post(path, json=modified).status_code, 409)
            fresh = dict(body, request_id="two")
            changed = self.api.post(path, json=fresh)
            self.assertEqual(changed.status_code, 409)
            for code in ["600519.SH", "000001.SZ"]:
                self.assertIn(code, changed.json()["detail"])
            del fresh["confirmed_symbols"]
            self.assertIn(self.api.post(path, json=fresh).status_code, (400, 409, 422))
            confirmed = self.api.post(path, json=dict(modified, request_id="two")).raise_for_status().json()
            self.assertEqual(confirmed["symbols"], ["000001.SZ"])
        self.assertEqual(len(self.store.all("minute_paper")), 2)
        self.assertEqual(len(self.store.all("routines")), 2)

    def test_ranking_whole_strategy_and_priorities(self):
        def row(key, name, version, opening, profit):
            return {"id": key, "strategy": {"name": name, "version": version, "interval": 5},
                    "started_at": day(9).isoformat(), "stopped_at": None,
                    "days": [] if opening is None else [{"date": "2025-01-06", "opening": opening, "profit": profit}]}
        accounts = [row("1", "a", 1, 100, 3), row("2", "a", 2, 900, -2),
                    row("3", "b", 1, 100, 1), row("4", "c", 1, 100, -2),
                    row("5", "d", 1, 100, 5), row("6", "e", 1, 100, 12),
                    row("7", "e", 1, None, 0), row("8", "f", 1, 0, 3)]
        self.assertFalse(service.leaders(accounts, day(15, 29))["items"])
        ranks = service.leaders(accounts, day(16))
        self.assertEqual(ranks["pending"], ["e", "f"])
        self.assertEqual([r["name"] for r in ranks["items"]], ["d", "b", "a"])
        self.assertEqual(ranks["items"][2]["return_pct"], .1)
        self.assertEqual(ranks["items"][2]["accounts"], 2)
        self.assertFalse(service.leaders(accounts, day(16).replace(day=7))["items"])

    def test_automatic_update_restart_and_isolation(self):
        self.assertEqual(self.api.post(self.path, json=dict(self.body, authorized=False)).status_code, 400)
        row = self.api.post(self.path, json=self.body).json()
        self.assertEqual(self.api.post(self.path, json=self.body).json(), row)
        actions = self.path + "/" + row["id"]
        manager = self.app.state.simulation
        self.assertFalse(self.store.all("routines"))
        self.time.return_value = day(16)
        self.assertEqual(self.api.get(self.path + "/leaders").json()["pending"], [row["strategy"]["name"]])
        batches = minute_fixture.sample(row["symbols"], [15])[0]
        batches[15] = batches[15][:16]

        async def race():
            manager.tick(day(16))
            a = manager.launch(row["id"], day(16))
            self.assertIs(a, manager.launch(row["id"], day(16)))
            await a

        with patch.object(service.paper.market, "trading_days", return_value={day(9).date()}), \
                patch.object(minute_feed, "load", return_value=(batches, [])) as load:
            self.api.portal.call(race)
            now = self.api.get(self.path).json()["items"][0]
            self.assertFalse(now["error"])
            self.assertEqual(len(now["days"]), 1)
            self.assertEqual(self.api.post(actions + "/advance", json={}).json(), now)
            self.assertEqual(load.call_count, 1)
            rank = self.api.get(self.path + "/leaders").json()["items"][0]
            self.assertEqual(rank["id"], row["id"])
            self.assertAlmostEqual(rank["return_pct"], now["days"][0]["return_pct"])
            self.assertTrue(self.api.post(actions + "/stop", json={"rev": now["rev"]}).json()["stopped_at"])

    def test_failed_automatic_update_backoff_and_recovery(self):
        row = self.api.post(self.path, json=self.body).json()
        manager = self.app.state.simulation

        async def ticks():
            manager.tick(day(10))
            await asyncio.gather(*manager.active.values())
            manager.tick(day(10, 1))
            self.assertFalse(manager.active)

        with patch.object(service.paper, "advance", side_effect=OSError("private-marker")) as call:
            self.api.portal.call(ticks)
            self.assertEqual(call.call_count, 1)
            public = self.api.get(self.path).json()["items"][0]
            self.assertTrue(public["error"])
            self.assertNotIn("private-marker", str(public))
        with patch.object(service.paper, "advance", return_value=row):
            public = self.api.post(self.path + "/" + row["id"] + "/advance", json={}).json()
            self.assertEqual(public["error"], "")
