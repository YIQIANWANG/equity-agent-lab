"""Offline pool lifecycles, historical visibility and fixed discussion references."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from threading import Barrier
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab import market
from equity_agent_lab.backtest.data import fingerprint
from equity_agent_lab.workbench import context, paper
from equity_agent_lab.workbench.store import Store

POOLS = "/api/pools"
REMOVE = {"action": "remove", "reason": "调整研究范围", "authorized": True}
INVALIDATE = {"action": "invalidate", "reason": "季度订单减少", "authorized": True}


def path(entry):
    return POOLS + "/" + entry["id"]


class PoolTests(ServiceCase):
    def setUp(self):
        # Seed the strategy catalog before the first simulated decision.
        clock = patch("equity_agent_lab.workbench.store.now", return_value="2025-01-19T00:00:00+00:00")
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        network = patch.object(market.common, "urlopen", side_effect=AssertionError("offline"))
        network.start()
        self.addCleanup(network.stop)
        super().setUp()
        self.at("2025-01-20T09:30")
        common = {"symbol": "sh600001", "source": "合成公告第 2 页", "invalid_if": "客户取消订单",
                  "previous_id": None, "authorized": True}
        self.research = dict(common, pool="research", reason="新客户有望改善收入结构")
        self.strategy = dict(common, pool="strategy", trigger="连续下跌一天", strategy_id=self.ids[0])

    def at(self, local):
        instant = datetime.fromisoformat(local).replace(tzinfo=market.SHANGHAI)
        self.clock.return_value = instant.astimezone(timezone.utc).isoformat()
        return instant

    def get(self, url, **params):
        response = self.api.get(url, params=params)
        response.raise_for_status()
        return response.json()

    def post(self, url, body):
        response = self.api.post(url, json=body)
        response.raise_for_status()
        return response.json()

    def write(self, url, body):
        response = self.post(url, body)
        self.assertTrue(response["created"])
        return response["item"]

    def account(self):
        account = paper.activate(self.store, self.ids[0], self.strategy["symbol"],
                                 now=datetime.fromisoformat(self.clock.return_value))
        return {"kind": "paper", "id": account["id"], "authorized": True}

    def test_real_paper_link_can_reuse_its_hidden_sample_key(self):
        entry = self.write(POOLS, self.strategy)
        account = self.account()
        ref = fingerprint(["pool-link", entry["id"], "paper", account["id"]])
        old = self.store.put("pool_links", ref, {"entry_id": entry["id"], "kind": "paper",
                                                 "target_id": account["id"], "synthetic": True})
        url = path(entry) + "/links"
        link, = self.write(url, account)["links"]
        self.assertFalse(link["synthetic"])
        self.assertFalse(self.post(url, account)["created"])
        with self.store.connection() as conn:
            saved, = conn.execute("SELECT body FROM records WHERE kind='legacy-sample:pool_links' AND id=?", (ref,))
        self.assertEqual(json.loads(saved[0]), old)

    def test_pool_kind_and_exact_strategy_version_are_independent(self):
        company = self.write(POOLS, self.research)
        first = self.write(POOLS, self.strategy)
        base = self.get("/api/strategies")[0]
        spec = {k: v for k, v in base.items() if k != "id"}
        updated = self.post("/api/strategies", dict(spec, version=2, entry={"consecutive_down": 2}))
        second = self.write(POOLS, dict(self.strategy, symbol="600001", strategy_id=updated["id"],
                                       trigger="连续下跌两天"))
        self.assertIsNone(company["strategy"])
        self.assertIsNone(company["trigger"])
        self.assertIsNone(first["reason"])
        self.assertEqual(first["strategy"], {"id": base["id"], "name": base["name"], "version": 1})
        self.assertEqual(second["strategy"], {"id": updated["id"], "name": base["name"], "version": 2})
        for item in (company, first, second):
            self.assertEqual((item["symbol"], item["version"]), ("600001.SH", 1))
        self.assertCountEqual(self.get(POOLS)["items"], [company, first, second])
        self.write(path(first) + "/close", INVALIDATE)
        self.assertEqual(self.get(path(company)), company)
        self.assertEqual(self.get(path(second)), second)

    def test_strategy_must_be_available_and_admit_the_symbol_on_the_entry_day(self):
        base = self.get("/api/strategies")[0]
        spec = {k: v for k, v in base.items() if k != "id"}
        self.at("2025-01-20T10:00")
        updated = self.post("/api/strategies", dict(
            spec, version=2, schema_version=2, market={}, factors={}, risk={},
            execution={"timing": "next_open", "on_blocked": "defer"},
            universe={"source": "fixture", "known_on": "2025-01-21", "symbols": ["600001"]}))
        body = dict(self.strategy, strategy_id=updated["id"])
        for moment in ("2025-01-20T09:59", "2025-01-20T23:59:59.999999"):
            self.at(moment)
            self.assertIn(self.api.post(POOLS, json=body).status_code, (400, 409))
        self.at("2025-01-21T00:00")
        self.assertIn(self.api.post(POOLS, json=dict(body, symbol="000001")).status_code, (400, 409))
        self.assertEqual(self.get(POOLS)["items"], [])
        self.write(POOLS, body)

    def test_strict_fields_and_private_or_raw_notes_are_never_saved_or_echoed(self):
        entry = self.write(POOLS, self.research)
        secret = "https://example.org/?token=private-fixture"
        before = self.store.path.read_bytes()
        for url, body, changes in [
            (POOLS, self.research, [{"reason": None}, {"reason": " "}, {"pool": "other"}, {"symbol": "600001.SZ"},
                                    {"reason": "字" * 501}, {"invalid_if": ""}, {"source": "页" * 301},
                                    {"trigger": "多余"}, {"strategy_id": self.ids[0]}, {"source": secret},
                                    {"reason": '{"close": 12}'}, {"invalid_if": "密码：private-fixture"}]),
            (POOLS, self.strategy, [{"strategy_id": None}, {"strategy_id": "0" * 64}, {"trigger": None},
                                    {"trigger": "字" * 501}, {"trigger": secret}, {"reason": "多余"}]),
            (path(entry) + "/close", REMOVE, [{"reason": " "}, {"reason": secret}, {"action": "delete"}]),
            (path(entry) + "/links", {"kind": "paper", "id": "0" * 64, "authorized": True},
             [{"kind": "watch"}, {"id": secret}, {"id": "abcd"}, {"id": "1" * 64}]),
        ]:
            for change in changes:
                with self.subTest(url=url, change=change):
                    response = self.api.post(url, json=dict(body, **change))
                    self.assertIn(response.status_code, (400, 422))
                    self.assertNotIn("private-fixture", response.text)
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_token_confirmation_and_server_owned_fields_on_each_action(self):
        entry = self.write(POOLS, self.strategy)
        url = path(entry)
        unauthorized = {"X-Lab-Token": ""}
        for endpoint in (POOLS, url, url + "/options"):
            self.assertEqual(self.api.get(endpoint, headers=unauthorized).status_code, 403)
        for endpoint, body in ((POOLS, self.research), (url + "/close", REMOVE), (url + "/links", self.account())):
            self.assertEqual(self.api.post(endpoint, json=body, headers=unauthorized).status_code, 403)
            unconfirmed = {key: value for key, value in body.items() if key != "authorized"}
            self.assertIn(self.api.post(endpoint, json=unconfirmed).status_code, (400, 422))
            for change in [{"authorized": False}, {"authorized": "true"}, {"authorized": 1},
                           {"authorized": None}, {"version": 2}, {"entered_at": self.clock.return_value},
                           {"updated": self.clock.return_value}, {"label": "伪造来源"}, {"synthetic": False}]:
                with self.subTest(endpoint=endpoint, change=change):
                    response = self.api.post(endpoint, json=dict(body, **change))
                    self.assertIn(response.status_code, (400, 422))
        self.assertEqual(self.get(POOLS)["items"], [entry])

    def test_shanghai_end_of_day_and_microsecond_replay_never_uses_later_changes(self):
        account = self.account()
        began = self.at("2025-01-20T23:59:59.999999")
        first = self.write(POOLS, self.strategy)
        self.assertEqual(datetime.fromisoformat(first["entered_at"]), began)
        self.assertEqual([r["id"] for r in self.get(path(first) + "/options")], [account["id"]])
        linked = self.at("2025-01-21T00:00:00.123456")
        active = self.write(path(first) + "/links", account)
        link, = active["links"]
        self.assertEqual(set(link), {"id", "kind", "label", "synthetic", "updated"})
        self.assertEqual((link["id"], link["kind"]), (account["id"], "paper"))
        self.assertEqual(datetime.fromisoformat(link["updated"]), linked)
        self.assertEqual(self.get(path(first) + "/options"), [])
        ended = self.at("2025-01-21T10:30")
        closed = self.write(path(first) + "/close", INVALIDATE)
        self.assertEqual(datetime.fromisoformat(closed["closed"]["updated"]), ended)
        self.assertEqual(closed["closed"]["action"], "invalidate")
        self.at("2025-01-21T10:31")
        second = self.write(POOLS, dict(self.strategy, previous_id=first["id"], trigger="新一轮条件"))
        self.assertEqual((second["version"], second["previous_id"], second["links"]), (2, first["id"], []))
        for moment, expected in [
            ("2025-01-20T23:59:59.999998", []), ("2025-01-20", [first]),
            ("2025-01-21T00:00:00.1", [first]),
            ("2025-01-21T00:00:00.123455", [first]), ("2025-01-21T00:00:00.123456", [active]),
            ("2025-01-21T00:00:00.12346", [active]),
            ("2025-01-21T10:29:59", [active]), ("2025-01-21T10:30", [closed]),
            ("2025-01-21T10:31", [second, closed]), ("2025-01-21", [second, closed]),
        ]:
            with self.subTest(moment=moment):
                self.assertEqual(self.get(POOLS, as_of=moment)["items"], expected)
        self.assertEqual(self.get(POOLS, as_of="2025-01-21"), self.get(POOLS))

    def test_invalid_and_future_cutoffs_are_rejected(self):
        for cutoff in ("20250119", "2025-01-19 10:05", "2025-01-19T10:00Z", "2025-01-19T10:00+08:00",
                       "2025-01-19T25:00", "2024-02-30", "2025-01-20T09:30:00.000001", "2025-01-21"):
            with self.subTest(cutoff=cutoff):
                self.assertIn(self.api.get(POOLS, params={"as_of": cutoff}).status_code, (400, 422))

    def test_re_entry_uses_the_last_closed_round_of_the_same_group_only(self):
        first = self.write(POOLS, self.strategy)
        url = path(first) + "/close"
        next_body = dict(self.strategy, previous_id=first["id"], trigger="新条件")
        self.assertEqual(self.api.post(POOLS, json=next_body).status_code, 409)
        closed = self.write(url, REMOVE)
        self.assertEqual(closed["closed"]["action"], "remove")
        for bad in (dict(next_body, symbol="000001"), dict(next_body, strategy_id=self.ids[1]),
                    dict(self.research, previous_id=first["id"]), dict(next_body, previous_id=None)):
            self.assertEqual(self.api.post(POOLS, json=bad).status_code, 409)
        second = self.write(POOLS, next_body)
        for bad_url, bad in [(POOLS, dict(next_body, source="过期请求")), (url, INVALIDATE),
                             (url, dict(REMOVE, reason="修改旧原因")), (path(first) + "/links", self.account())]:
            self.assertEqual(self.api.post(bad_url, json=bad).status_code, 409)
        self.assertEqual(self.api.get(path(first) + "/options").status_code, 409)
        for endpoint, body in [(POOLS, self.strategy), (url, REMOVE)]:
            self.assertEqual(self.post(endpoint, body), {"created": False, "item": closed})
        self.assertEqual(self.get(POOLS)["items"], [second, closed])

    def race(self, url, bodies):
        gate = Barrier(len(bodies), timeout=5)

        def submit(body):
            gate.wait()
            return self.api.post(url, json=body)

        with ThreadPoolExecutor(len(bodies)) as pool:
            return list(pool.map(submit, bodies))

    def test_concurrent_retries_and_competing_closures_have_one_winner(self):
        account = self.account()
        saved = self.store.all("paper")
        self.assertTrue(saved)
        results = self.race(POOLS, [self.strategy, dict(self.strategy, symbol="600001.SH")] * 2)
        first, = self.get(POOLS)["items"]
        url = path(first)
        linked = self.race(url + "/links", [account] * 4)
        active = self.get(url)
        for responses, item in ((results, first), (linked, active)):
            self.assertEqual(sum(r.json()["created"] for r in responses), 1)
            self.assertTrue(all(r.json()["item"] == item for r in responses))
        self.assertEqual(len(active["links"]), 1)
        competing = self.race(url + "/close", [REMOVE, INVALIDATE])
        self.assertCountEqual([r.status_code for r in competing], [200, 409])
        closed, = [r.json()["item"] for r in competing if r.is_success]
        next_body = dict(self.strategy, previous_id=first["id"])
        competing = self.race(POOLS, [next_body, dict(next_body, trigger="另一触发条件")])
        self.assertCountEqual([r.status_code for r in competing], [200, 409])
        second, = [r.json()["item"] for r in competing if r.is_success]
        self.assertEqual(self.post(url + "/links", account), {"created": False, "item": closed})
        self.assertEqual(self.get(POOLS)["items"], [second, closed])
        self.assertEqual(self.store.all("paper"), saved)

    def test_discussions_resolve_original_pool_fields_after_restart(self):
        account = self.account()
        for body, role, field in ((self.research, "stock", "reason"), (self.strategy, "strategy", "trigger")):
            item = self.write(POOLS, body)
            request = {"title": "回顾入池依据", "context": {"kind": "pool", "id": item["id"]}}
            session = self.post("/api/sessions", request)
            self.assertEqual(session["role"], role)
            original = context.prompt(self.store, session["context"], "复核")
            self.write(path(item) + "/links", account)
            self.write(path(item) + "/close", INVALIDATE)
            self.write(POOLS, dict(body, previous_id=item["id"], source="新一轮资料"))
            reopened = self.post("/api/sessions", request)
            for ref in (session, reopened):
                self.assertEqual(context.prompt(Store(self.root), ref["context"], "复核"), original)
            for visible in (item["symbol"], body[field], body["invalid_if"], body["source"]):
                self.assertIn(visible, original)
            for hidden in ("新一轮资料", INVALIDATE["reason"], account["id"], '"links"', '"closed"', "sha256"):
                self.assertNotIn(hidden, original)

    def test_clock_rollback_hides_future_decisions_from_reads_retries_and_chat(self):
        account = self.account()
        first = self.write(POOLS, self.research)
        url = path(first)
        request = {"title": "回顾入池依据", "context": {"kind": "pool", "id": first["id"]}}
        session = self.post("/api/sessions", request)
        self.at("2025-01-20T09:31:30")
        self.write(url + "/links", account)
        self.at("2025-01-20T09:32")
        self.write(url + "/close", INVALIDATE)
        self.at("2025-01-20T09:31")
        self.assertEqual(self.get(url), first)
        self.assertEqual(self.post(POOLS, self.research), {"created": False, "item": first})
        self.assertEqual(self.api.post(url + "/links", json=account).status_code, 409)
        self.assertEqual(self.api.post(url + "/close", json=INVALIDATE).status_code, 409)
        self.at("2025-01-20T09:29")
        self.assertEqual(self.get(POOLS)["items"], [])
        for response in (self.api.get(url), self.api.get(url + "/options"),
                         self.api.post(POOLS, json=self.research), self.api.post(POOLS, json=self.strategy),
                         self.api.post(url + "/close", json=INVALIDATE), self.api.post("/api/sessions", json=request)):
            self.assertIn(response.status_code, (400, 409))
            self.assertNotIn(self.research["reason"], response.text)
            self.assertNotIn(INVALIDATE["reason"], response.text)
        with self.assertRaises(ValueError):
            context.prompt(self.store, session["context"], "复核")

    def test_tampered_pool_body_and_substituted_identity_never_reach_chat(self):
        item = self.write(POOLS, self.research)
        other = self.write(POOLS, dict(self.research, symbol="000001", source="另一个来源"))
        request = {"title": "回顾入池依据", "context": {"kind": "pool", "id": item["id"]}}
        original = self.store.get("pools", item["id"])
        missing_digest = {key: value for key, value in original.items() if key != "digest"}
        for row in (dict(original, source="被修改的来源"), self.store.get("pools", other["id"]), missing_digest):
            with closing(sqlite3.connect(self.store.path)) as conn, conn:
                conn.execute("UPDATE records SET body=? WHERE kind='pools' AND id=?", (json.dumps(row), item["id"]))
            for response in (self.api.get(POOLS), self.api.get(path(item)),
                             self.api.post("/api/sessions", json=request)):
                self.assertEqual(response.status_code, 400)
                self.assertNotIn(row["source"], response.text)
        self.assertEqual(self.store.all("sessions"), [])
