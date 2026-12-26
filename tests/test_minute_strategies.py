import json
from concurrent.futures import ThreadPoolExecutor

from lab_case import ServiceCase

from equity_agent_lab.workbench import minute_strategies
from equity_agent_lab.workbench.store import Store


class MinuteStrategies(ServiceCase):
    url = "/api/minute-strategies"

    def setUp(self):
        super().setUp()
        self.body = {"name": "动量-5m", "version": 1, "interval": 5, "fast": 3, "slow": 8}

    def test_defaults_and_daily_isolation(self):
        examples = self.api.get(self.url).json()
        self.assertEqual({(r["interval"], r["fast"], r["slow"]) for r in examples}, {(5, 3, 8), (15, 2, 5)})
        self.assertEqual(self.api.get(self.url).json(), examples)
        for example in examples:
            self.assertEqual(minute_strategies.strategy(Store(self.root), example["id"]), example)
        daily = self.api.get("/api/strategies").json()
        spec = self.api.post(self.url, json=dict(self.body, name=daily[0]["name"])).json()
        self.assertNotEqual(spec["id"], daily[0]["id"])
        self.assertEqual([spec[k] for k in ("commission_bps", "minimum_commission", "sell_tax_bps",
                                            "transfer_bps", "slippage_bps")], [3, 5, 5, 0.1, 10])
        self.assertEqual(self.api.get("/api/strategies").json(), daily)

    def test_intervals_and_immutable_versions(self):
        for n, interval in enumerate((1, 5, 15, 30, 60), start=1):
            payload = dict(self.body, interval=interval, version=n, minimum_commission=4.99)
            self.assertEqual(self.api.post(self.url, json=dict(payload, version=n+1)).status_code, 409)
            saved = self.api.post(self.url, json=payload).json()
            self.assertEqual(saved["interval"], interval)
            self.assertEqual(saved["minimum_commission"], 4.99)
            self.assertEqual(self.api.post(self.url, json=dict(payload, fast=2)).status_code, 409)
            self.assertEqual(minute_strategies.strategy(self.store, saved["id"]), saved)
        rows = [r for r in minute_strategies.strategies(self.store) if r["name"] == self.body["name"]]
        self.assertEqual([r["version"] for r in rows], [5, 4, 3, 2, 1])
        self.assertEqual(len({r["id"] for r in rows}), 5)

    def test_rejects_invalid_or_ambiguous_parameters(self):
        cases = [{"name": ""}, {"name": "x/y"}, {"name": "a"*65}, {"version": 0}, {"version": True},
                 {"interval": True}, {"interval": 5.0}, {"interval": 4}, {"interval": "5"},
                 {"fast": False}, {"fast": 8}, {"fast": 0}, {"slow": 2}, {"slow": 501},
                 {"commission_bps": -1}, {"minimum_commission": 2.001}, {"sell_tax_bps": "5"},
                 {"transfer_bps": 0.00001}, {"slippage_bps": 1001}, {"slippage_bps": False}, {"id": "x"}]
        for changes in cases:
            with self.subTest(changes=changes):
                self.assertEqual(self.api.post(self.url, json=dict(self.body, **changes)).status_code, 422)
        self.assertEqual(len(minute_strategies.strategies(self.store)), 2)

    def test_competing_edits_and_damaged_definition(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda fast: self.api.post(self.url, json=dict(self.body, fast=fast)), [2, 3]))
        self.assertEqual(sorted(r.status_code for r in results), [200, 409])
        key = next(r.json()["id"] for r in results if r.status_code == 200)
        damaged = self.store.get("minute_strategies", key)
        damaged["definition"]["slow"] = 12
        with self.store.connection() as conn:
            conn.execute("UPDATE records SET body=? WHERE kind=? AND id=?",
                         (json.dumps(damaged), "minute_strategies", key))
        with self.assertRaisesRegex(ValueError, "指纹"):
            minute_strategies.strategy(self.store, key)
