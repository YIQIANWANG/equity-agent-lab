from datetime import date, datetime
from unittest.mock import patch

import minute_fixture
from lab_case import ServiceCase

from equity_agent_lab import market
from equity_agent_lab.backtest import intraday
from equity_agent_lab.workbench import minute_feed
from equity_agent_lab.workbench import minute_validation as validation


class MinuteComparison(ServiceCase):
    url = "/api/minute-validation"

    def setUp(self):
        super().setUp()
        offline = patch.object(market.common, "urlopen", side_effect=AssertionError("offline"))
        offline.start()
        self.addCleanup(offline.stop)
        self.specs = self.api.get("/api/minute-strategies").json()
        self.versions = [s["id"] for s in self.specs]
        self.payload = {"symbol": "600519", "source": "online", "strategies": self.versions, "cash": 1000000,
                        "start": "2025-01-06", "end": "2025-01-08"}
        self.now = datetime(2025, 1, 8, 15, 30, tzinfo=market.SHANGHAI)
        self.days = {date(2025, 1, d) for d in (6, 7, 8)}
        for mock in (patch.object(market, "trading_days", return_value=self.days),
                     patch.object(minute_feed, "load",
                                  side_effect=lambda symbols, days, intervals, now:
                                  (minute_fixture.sample(symbols, intervals)[0], []))):
            mock.start()
            self.addCleanup(mock.stop)

    def call(self, body):
        response = self.api.post(self.url, json=body)
        response.raise_for_status()
        return response.json()

    def check_independent(self, body, symbols):
        combined = self.call(body)
        self.assertEqual(combined["symbols"], symbols)
        self.assertEqual((combined["start"], combined["end"]), ("2025-01-06", "2025-01-08"))
        self.assertEqual(len(combined["traces"]), len(body["strategies"]))
        for trace, key in zip(combined["traces"], body["strategies"]):
            self.assertEqual(trace, self.call(dict(body, strategies=[key]))["traces"][0])
            spec = trace["strategy"]
            self.assertEqual(spec["id"], key)
            interval = spec["interval"]
            inputs = minute_fixture.sample(symbols, [interval])[0][interval]
            independent = intraday.advance(intraday.initial(symbols, body["cash"]), spec, inputs)
            self.assertEqual(trace["curve"], independent["curve"])
            self.assertEqual(trace["orders"], independent["orders"])
            self.assertEqual(len(trace["curve"]), 720 // interval)
            metrics = trace["metrics"]
            self.assertAlmostEqual(metrics["return_pct"], (metrics["final_equity"] / body["cash"] - 1) * 100)
            self.assertEqual(metrics["final_equity"], independent["state"]["equity"])
            for key in ("fees", "fills", "max_drawdown_pct"):
                self.assertEqual(metrics[key], independent["state"][key])
        return combined

    def test_single_and_group_match_independent(self):
        result = self.check_independent(self.payload, ["600519.SH"])
        self.assertEqual(result["source"], "online")
        for symbol in ("600519", "000001"):
            self.api.post("/api/watch/quick", json={"symbol": symbol, "groups": ["样例"]}).raise_for_status()
        group = dict(self.payload, group="样例", strategies=self.versions[::-1])
        del group["symbol"]
        result = self.check_independent(group, ["000001.SZ", "600519.SH"])
        self.assertIn("当前自选组", str(result["warnings"]))
        self.assertNotIn("volume_lots", str(result))
        self.assertFalse(self.store.all("charts"))

    def test_block_ambiguous_or_invalid_inputs(self):
        for case in ({"group": "全部"}, {"symbol": None}, {"symbol": None, "group": "不存在"},
                     {"symbol": "invalid"}, {"strategies": self.versions * 2}, {"strategies": []},
                     {"strategies": self.ids}, {"strategies": self.versions * 5}, {"cash": False},
                     {"cash": 1.001}, {"cash": 0}, {"start": None}, {"source": "sample"},
                     {"source": "online", "start": "2025-01-07", "end": "2025-01-06"}, {"save": True}):
            with self.subTest(change=case):
                response = self.api.post(self.url, json=dict(self.payload, **case))
                self.assertIn(response.status_code, (400, 422))

    def test_same_calendar_missing_day_and_cutoff(self):
        body = validation.Comparison(**self.payload)
        batches, _ = minute_fixture.sample(["600519.SH"], [5, 15])
        with patch.object(market, "trading_days", return_value=self.days), \
                patch.object(minute_feed, "load", return_value=(batches, ["测试数据"])) as lookup:
            with self.assertRaisesRegex(ValueError, "15:30"):
                validation.compare(self.store, body, now=self.now.replace(minute=29))
            lookup.assert_not_called()
            result = validation.compare(self.store, body, now=self.now)
            lookup.assert_called_once_with(["600519.SH"], self.days, {5, 15}, self.now)
            self.assertEqual(self.call(self.payload), result)
            del batches[5][48:96]
            with self.assertRaisesRegex(ValueError, "完整区间"):
                validation.compare(self.store, body, now=self.now)

    def test_rejection_and_warmup_are_distinct(self):
        last = self.api.post("/api/minute-strategies", json={
            "name": "慢线", "version": 1, "interval": 60, "fast": 1, "slow": 500}).json()
        result = self.call(dict(self.payload, cash=10, strategies=[self.versions[0], last["id"]]))
        warnings = str(result["warnings"])
        self.assertIn("预热", warnings)
        self.assertIn("拒单", warnings)
        self.assertTrue(all(t["metrics"]["fills"] == 0 for t in result["traces"]))
