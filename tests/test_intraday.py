import json
import unittest
from datetime import date

from equity_agent_lab.backtest.intraday import advance, initial
from equity_agent_lab.market.minutes import INTERVALS, bar_ends

A, B = "600001.SH", "000001.SZ"
RULE = {"id": "demo", "name": "demo", "version": 1, "interval": 60, "fast": 1, "slow": 2, "commission_bps": 3,
        "minimum_commission": 5, "sell_tax_bps": 5, "transfer_bps": .1, "slippage_bps": 10}


def sample(prices, other=None, interval=60):
    ends = [stamp.isoformat() for day in (3, 4, 5) for stamp in bar_ends(date(2025, 2, day), interval)]

    def bar(pair):
        opening, close = pair if isinstance(pair, tuple) else (pair, pair)
        return {"open": opening, "high": max(pair) if isinstance(pair, tuple) else close,
                "low": min(opening, close), "close": close, "volume_lots": 1000, "limit_up": None, "limit_down": None}

    result = []
    for i, p in enumerate(prices):
        bars = {A: bar(p)}
        if other:
            bars[B] = bar(other[i])
        result.append({"time": ends[i], "bars": bars})
    return result


class IntradayTests(unittest.TestCase):
    def test_next_open_lunch_t_plus_one_and_cash(self):
        frames = sample([9, 10, (10, 8), 9, 11])
        result = advance(initial([A], 10000), RULE, frames)
        buy, blocked, sell = result["orders"]
        self.assertIn("11:30", buy["signal_time"])
        self.assertIn("14:00", buy["time"])
        self.assertEqual((buy["price"], buy["shares"], buy["fees"]), (10.01, 900, 5.09))
        self.assertEqual((blocked["reason"], blocked["status"]), ("t_plus_one", "deferred"))
        self.assertEqual((sell["price"], sell["shares"], sell["fees"]), (10.99, 900, 10.05))
        self.assertEqual(sell["signal_time"], blocked["signal_time"])
        self.assertEqual(result["state"]["cash"], 10866.86)
        self.assertEqual(result["state"]["fees"], 15.14)
        self.assertEqual(result["state"]["equity"], 10866.86)
        self.assertAlmostEqual(result["state"]["max_drawdown_pct"], 18.1409)

    def test_all_intervals_json_resume_and_same_prefix(self):
        for step in INTERVALS:
            spec = dict(RULE, interval=step)
            frames = sample(([9, 10, (10, 8), 9] * (120 // step)), interval=step)
            empty = initial([A], 10000)
            whole = advance(empty, spec, frames)
            carried = empty
            orders, curve = [], []
            for part in (frames[:2], frames[2:3], frames[3:240//step], frames[240//step:]):
                batch = advance(carried, spec, part)
                orders.extend(batch["orders"])
                curve.extend(batch["curve"])
                carried = json.loads(json.dumps(batch["state"]))
            self.assertEqual(whole, {"orders": orders, "curve": curve, "state": carried})
            self.assertNotIn("volume_lots", str(carried))
            self.assertIsNone(empty["last_time"])
            # The third bar's closing price cannot alter its own entry.
            changed = sample([9, 10, (10, 12)], interval=step)
            self.assertEqual(whole["orders"][0], advance(empty, spec, changed)["orders"][0])

    def test_zero_volume_cannot_change_prices_or_override_held_value(self):
        frames = sample([9.8, 9.95, 10, 10.5])
        flat = frames[-1]["bars"][A]
        flat["volume_lots"] = 0
        saved = advance(initial([A], 10000), RULE, frames[:-1])["state"]
        self.assertEqual(saved["positions"][A]["shares"], 900)
        for checkpoint, batch in [(initial([A], 10000), frames), (saved, frames[-1:])]:
            with self.assertRaisesRegex(ValueError, "零成交量"):
                advance(checkpoint, RULE, batch)
        flat.update(open=10, low=10, close=10)
        with self.assertRaisesRegex(ValueError, "零成交量"):
            advance(saved, RULE, frames[-1:])
        flat["high"] = 10
        resumed = advance(saved, RULE, frames[-1:])["state"]
        self.assertEqual(resumed["equity"], 9985.91)
        self.assertEqual(resumed["positions"], saved["positions"])
        self.assertEqual(resumed["last_time"], frames[-1]["time"])

    def test_limit_pause_and_expired_order(self):
        frames = sample([9, 10, 11, 11, (11, 9), 8, 10])
        frames[2]["bars"][A]["limit_up"] = 11
        frames[3]["bars"][A]["volume_lots"] = 0
        frames[5]["bars"][A]["limit_down"] = 8
        result = advance(initial([A], 10000), RULE, frames)
        self.assertEqual([r["reason"] for r in result["orders"]],
                         ["limit_up", "suspended", None, "t_plus_one", "t_plus_one"])
        self.assertEqual(result["state"]["positions"][A]["count"], 6)
        frames[2]["bars"][A].update(open=11, high=11, low=8, close=8)
        cancelled = advance(initial([A], 10000), RULE, frames[:3])
        self.assertIsNone(cancelled["state"]["positions"][A]["pending"])
        frames = sample([9, 10, (10, 9), 8, 7, 6])
        frames[4]["bars"][A]["limit_down"] = 7
        self.assertEqual([r["reason"] for r in advance(initial([A], 10000), RULE, frames)["orders"]],
                         [None, "t_plus_one", "limit_down", None])

    def test_portfolio_sells_first_equal_initial_budgets(self):
        frames = sample([9, 10, 10, 8, 12], [11, 10, 9, 11, 10])
        result = advance(initial([A, B], 10000), RULE, frames)
        self.assertEqual([(o["side"], o["symbol"], o["shares"]) for o in result["orders"]],
                         [("buy", A, 400), ("sell", A, 400), ("buy", B, 400)])
        self.assertEqual(result, advance(initial([B, A], 10000), RULE, frames))
        low = advance(initial([A], 100), RULE, sample([9, 10, 10]))
        self.assertEqual(low["orders"][0]["reason"], "insufficient_cash")
        self.assertEqual(low["state"]["cash"], 100)
        self.assertEqual(low["state"]["fills"], 0)

    def test_missing_invalid_and_incomplete_inputs(self):
        frames = sample([9, 10, 10, 8, 12])
        for bad in (frames[1:2] + frames[3:], frames[2:3] + frames[4:], frames + frames,
                    [dict(frames[0], time="2025-02-03T12:30:00+08:00")],
                    [dict(frames[0], time="2025-02-03T10:30:00")], [dict(frames[0], bars={})]):
            with self.assertRaises(ValueError):
                advance(initial([A], 10000), RULE, bad)
        for change in ({"low": 10}, {"high": 8}, {"volume_lots": -1}, {"limit_up": 8},
                       {"open": 9.001}, {"low": float("nan")}, {"close": True}, {"cash_dividend": 1}):
            with self.assertRaises(ValueError):
                advance(initial([A], 10000), RULE,
                        [dict(frames[0], bars={A: dict(frames[0]["bars"][A], **change)})])
        state = advance(initial([A], 10000), RULE, frames[:2])["state"]
        with self.assertRaises(ValueError):
            advance(state, dict(RULE, version=2), frames[2:])
        with self.assertRaises(ValueError):
            initial([A, A], 10000)
