import json
from concurrent.futures import ThreadPoolExecutor

from lab_case import ServiceCase
from equity_agent_lab.workbench import minute_strategies
from equity_agent_lab.workbench.store import Store


class MinuteStrategies(ServiceCase):
    url = "/api/minute-strategies"
    body = dict(name="动量-5m", version=1, interval=5, fast=3, slow=8)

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
        cases = [dict(name=""), dict(name="x/y"), dict(name="a"*65), dict(version=0), dict(version=True),
                 dict(interval=True), dict(interval=5.0), dict(interval=4), dict(interval="5"),
                 dict(fast=False), dict(fast=8), dict(fast=0), dict(slow=2), dict(slow=501),
                 dict(commission_bps=-1), dict(minimum_commission=2.001), dict(sell_tax_bps="5"),
                 dict(transfer_bps=0.00001), dict(slippage_bps=1001), dict(slippage_bps=False), dict(id="x")]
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
