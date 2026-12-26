import asyncio
from datetime import date, datetime
from unittest.mock import patch

from lab_case import ServiceCase
from validation_fixture import SAMPLES

from equity_agent_lab.market import SHANGHAI
from equity_agent_lab.providers import read_json
from equity_agent_lab.workbench import routine_strategy as replay
from equity_agent_lab.workbench.analysis import Analysis, analyze


class RoutineStrategyTests(ServiceCase):
    def test_intraday_uses_closed_days_and_returns_metrics_only(self):
        sample = dict(read_json(SAMPLES / "backtest.json"), source="tencent")
        days = {date.fromisoformat(r["date"]) for r in sample["data"]}
        sid = next(r["id"] for r in self.api.get("/api/strategies").json() if r["name"] == "three-down")
        now = datetime(2025, 1, 18, 11, tzinfo=SHANGHAI)
        with patch.object(replay, "trading_days", return_value=days), \
                patch.object(replay, "online_history", return_value=sample) as fetch:
            result = asyncio.run(replay.run(self.store, ["600001.SH"], sid, now))
            self.assertEqual(result["results"], [{"symbol": "600001.SH", "return_pct": 3.7972,
                                                  "fills": 2, "rejections": {}, "as_of": "2025-01-17"}])
            self.assertEqual(fetch.call_args.args[-1], "2025-01-17")
            days.add(date(2025, 1, 20))
            with self.assertRaises(ValueError):
                asyncio.run(replay.run(self.store, ["600001.SH"], sid, now.replace(day=20, hour=16)))

    def test_revoked_before_model_call(self):
        with patch("equity_agent_lab.workbench.watch.snapshot",
                   return_value={"as_of": "2025-01-17", "source": "tencent", "warnings": [],
                                 "values": [{"label": "测试", "value": "1"}]}), \
                patch("equity_agent_lab.workbench.writing.generate") as call:
            with self.assertRaisesRegex(ValueError, "授权已撤销"):
                asyncio.run(analyze(self.app.state.chat, Analysis(request_id="test", symbol="600001.SH",
                                    kind="technical", authorized=True), model_id="a" * 32,
                                    permitted=lambda: False))
            call.assert_not_awaited()
