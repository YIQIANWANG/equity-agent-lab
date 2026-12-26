"""Optional workbench projections of the existing M3 synthetic holdout."""
import json
import unittest
from pathlib import Path

from equity_agent_lab.research import validate

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


class TraceTests(unittest.TestCase):
    def setUp(self):
        self.plan = read("examples/screen.json")
        self.data = read("tests/fixtures/research.json")
        self.strategies = [read(f"examples/strategies/{name}-down.json") for name in ("three", "one")]

    def evaluate(self, **kwargs):
        return validate(self.plan, self.strategies, data=self.data,
                        train_end="2025-01-17", end="2025-01-24", **kwargs)

    def test_traces_are_detached_from_the_original_summary_and_fingerprints(self):
        baseline, traces = self.evaluate(), []
        result = self.evaluate(traces=traces)
        self.assertEqual(result, baseline)
        self.assertEqual(result["run_sha256"],
                         "c5ec29debc11dc804d181e1d35d1a7f2dc8add62a924df9b7f66c15b9eea0ee3")
        self.assertEqual([(t["phase"], t["name"], t["version"]) for t in traces], [
            ("training", "one-down", 1), ("training", "three-down", 1),
            ("out_of_sample", "three-down", 1)])
        for trace in traces:
            phase = result[trace["phase"]]
            row, = [r for r in phase["results"] if r["strategy"]["name"] == trace["name"]]
            self.assertEqual(set(trace), {"phase", "name", "version", "curve", "orders",
                                          "metrics", "excess_return_pp"})
            self.assertEqual(trace["metrics"], row["portfolio"])
            self.assertEqual(trace["excess_return_pp"], row["excess_return_pp"])
            curve = trace["curve"]
            self.assertTrue(all(set(p) == {"date", "nav", "benchmark"} for p in curve))
            self.assertEqual(curve[0], {"date": phase["anchor"], "nav": 1, "benchmark": 1})
            self.assertEqual([p["date"] for p in curve], [day for day in self.data["sessions"]
                                                           if phase["anchor"] <= day <= phase["end"]])
            for key, source in (("nav", "portfolio"), ("benchmark", "benchmark")):
                self.assertAlmostEqual((curve[-1][key] - 1) * 100, row[source]["return_pct"], places=6)
            self.assertEqual(sum(o["status"] == "filled" for o in trace["orders"]), row["fills"])
            self.assertTrue(all(o["symbol"] in phase["inputs"] for o in trace["orders"]))
        traces[0]["metrics"]["return_pct"] = 90
        self.assertEqual(result, baseline)

    def test_independent_accounts_reset_and_holdout_changes_do_not_leak(self):
        before, after = [], []
        self.evaluate(traces=before)
        self.assertEqual([p["nav"] for p in before[1]["curve"]],
                         [1, .995548, .999548, 1.003548, 1.007548, 1.011548, 1.018986])
        self.assertEqual(before[2]["curve"][-1],
                         {"date": "2025-01-24", "nav": 1.004548, "benchmark": .98019802})
        self.data["benchmark"]["data"][-1]["close"] = 110
        self.evaluate(traces=after)
        self.assertEqual(before[:2], after[:2])
        self.assertNotEqual(before[-1]["curve"][-1]["benchmark"], after[-1]["curve"][-1]["benchmark"])
        self.assertEqual(before[-1]["orders"], after[-1]["orders"])

    def test_confirmed_suspension_retains_mark_and_delayed_order(self):
        history = self.data["histories"]["600036.SH"]
        date = history["data"].pop(4)["date"]
        history["missing_dates"] = [date]
        self.plan["suspended_dates"] = {"600036.SH": [date]}
        traces = []
        self.evaluate(traces=traces)
        self.assertEqual(traces[0]["curve"][1], {"date": date, "nav": 1, "benchmark": .99})
        self.assertEqual([(o["symbol"], o["date"], o["status"]) for o in traces[0]["orders"]],
                         [("600036.SH", date, "deferred"), ("600036.SH", "2025-01-13", "filled"),
                          ("600036.SH", "2025-01-14", "filled")])

    def test_missing_holdout_never_exposes_partial_traces(self):
        self.data["benchmark"]["data"].pop()
        traces = []
        with self.assertRaises(ValueError):
            self.evaluate(traces=traces)
        self.assertEqual(traces, [])
        with self.assertRaisesRegex(ValueError, "空列表"):
            self.evaluate(traces=["old"])
