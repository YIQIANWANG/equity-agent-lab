"""M3 outputs generated only from the repository's synthetic bundle."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from equity_agent_lab.analysis.handoff import read_selection
from equity_agent_lab.backtest.data import fingerprint
from equity_agent_lab.research import screen, validate
from equity_agent_lab.storage import save_research

ROOT = Path(__file__).resolve().parents[1]
A, B, C = "600036.SH", "000001.SZ", "600519.SH"


def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def rehash(record):
    keys = ("method", "plan", "evidence", "unavailable", "excluded", "selected")
    record["run_sha256"] = fingerprint([record[k] for k in keys])


class AnalysisHandoffTest(unittest.TestCase):
    def setUp(self):
        offline = patch("equity_agent_lab.market.common.urlopen", side_effect=AssertionError("offline"))
        offline.start()
        self.addCleanup(offline.stop)
        self.plan = load("examples/screen.json")
        self.bundle = load("tests/fixtures/research.json")
        self.record = screen(self.plan, self.bundle)

    def test_live_and_saved_screen_and_holdout_match(self):
        holdout = validate(self.plan, [load("examples/strategies/one-down.json")], train_end="2025-01-17",
                           end="2025-01-24", data=self.bundle)
        expected = read_selection(self.record)
        self.assertEqual(set(expected), {"as_of", "selected", "plan", "run_sha256",
                                         "warnings", "sources"})
        self.assertEqual(expected["selected"], [A, B])
        self.assertEqual(expected["sources"], {A: "synthetic", B: "synthetic"})
        self.assertEqual(expected["run_sha256"], self.record["run_sha256"])
        with TemporaryDirectory() as tmp:
            for result in (self.record, holdout):
                self.assertEqual(read_selection(result), expected)
                saved = json.loads(save_research(result, Path(tmp)).read_text(encoding="utf-8"))
                self.assertNotIn("factors", saved.get("selection", saved)["ranking"][0])
                self.assertEqual(read_selection(saved), expected)

    def test_ignore_untrusted_text_values_and_later_results(self):
        before = read_selection(self.record)
        self.record["warnings"] = ["PRIVATE_RESPONSE"]
        self.record["ranking"][0]["factors"] = {"PRIVATE_RESPONSE": object()}
        wrapped = {"method": "holdout-v1", "selection": self.record,
                   "training": object(), "out_of_sample": object(), "run_sha256": "ignored"}
        self.assertEqual(read_selection(wrapped), before)
        before["selected"].clear()
        before["plan"]["rank_by"][0].clear()
        self.assertEqual(read_selection(wrapped)["selected"], [A, B])

    def test_invalid_shapes_or_stale_fingerprint(self):
        for bad in (None, [], {}, {"method": "holdout-v1"}, {"method": "screen-v1"},
                    {"method": "other", "selection": self.record},
                    dict(self.record, run_sha256="0" * 64), dict(self.record, as_of="2025-01-10"),
                    dict(self.record, selected=[]), dict(self.record, unavailable=["PRIVATE_RESPONSE"])):
            with self.assertRaises(ValueError) as exc:
                read_selection(bad)
            self.assertNotIn("PRIVATE_RESPONSE", str(exc.exception))
        self.record["plan"]["lookback"] += 1
        with self.assertRaisesRegex(ValueError, "指纹"):
            read_selection(self.record)

    def test_check_ranking_independently_of_digest(self):
        for ranking in (None, [], [{"rank": True, "symbol": A}, {"rank": 2, "symbol": B}],
                        [{"rank": 1, "symbol": B}, {"rank": 2, "symbol": A}],
                        [{"rank": 1, "symbol": A}, {"rank": 2, "symbol": A}],
                        self.record["ranking"] + [{"rank": 3, "symbol": C}]):
            with self.assertRaises(ValueError):
                read_selection(dict(self.record, ranking=ranking))

    def test_consistency_even_with_recomputed_digest(self):
        for mutate in (
            lambda r: r["selected"].reverse(),
            lambda r: r["plan"]["universe"]["members"][0].update(symbol="000001.SH"),
            lambda r: r["plan"]["filters"]["momentum_pct"].update(max=5),
            lambda r: r["evidence"].pop(A),
            lambda r: r["evidence"][A].update(source="PRIVATE_RESPONSE /"),
            lambda r: r["evidence"][A].update(history_sha256="invalid"),
            lambda r: r["evidence"][A].update(suspended_dates=[r["as_of"]]),
            lambda r: r["excluded"][0].update(failed=["unknown"]),
        ):
            record = deepcopy(self.record)
            mutate(record)
            rehash(record)
            with self.assertRaises(ValueError) as exc:
                read_selection(record)
            self.assertNotIn("PRIVATE_RESPONSE", str(exc.exception))

    def test_suspended_and_nonpositive_eps_have_distinct_evidence(self):
        cutoff = self.plan["as_of"]
        self.plan.update(report_period="2023-12-31", suspended_dates={C: [cutoff]})
        self.plan["filters"]["pe"] = {"min": 1}
        suspended = self.bundle["histories"][C]
        suspended["data"] = [r for r in suspended["data"] if r["date"] != cutoff]
        suspended["missing_dates"] = [cutoff]
        self.bundle["financials"] = {
            code: {"symbol": code, "market": code[-2:], "currency": "CNY", "kind": "financials",
                   "source": "synthetic", "timezone": "Asia/Shanghai", "period": "2023-12-31",
                   "report": "RPT_F10_FINANCE_MAINFINADATA", "as_of": cutoff,
                   "notice_date": "2024-03-31", "update_date": "2024-04-01",
                   "data": {"basic_eps": {"field": "EPSJB", "unit": "CNY/股", "value": eps}}}
            for code, eps in [(A, -1), (B, 2)]
        }
        record = screen(self.plan, self.bundle)
        self.assertEqual(read_selection(record)["selected"], [B])
        record["evidence"][B]["update_date"] = cutoff
        rehash(record)
        with self.assertRaisesRegex(ValueError, "时点"):
            read_selection(record)
