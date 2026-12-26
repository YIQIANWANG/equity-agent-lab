"""Offline integration of historical screening, financial disclosures and peer reviews."""

import json
import unittest
from copy import deepcopy
from decimal import Decimal, localcontext
from pathlib import Path
from unittest.mock import patch

from equity_agent_lab import market
from equity_agent_lab.analysis import analyze
from equity_agent_lab.research import screen


ROOT = Path(__file__).resolve().parents[1]
A, B, C = "600036.SH", "000001.SZ", "601166.SH"
CURRENT, PREVIOUS = "2024-09-30", "2023-09-30"
AS_OF = "2025-01-09"


def load(name):
    directory = ROOT / ("examples" if name == "screen" else "tests/fixtures")
    return json.loads((directory / (name + ".json")).read_text())


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        network = patch("equity_agent_lab.market.common.urlopen", side_effect=AssertionError("offline"))
        network.start()
        self.addCleanup(network.stop)
        self.selection = screen(load("screen"), load("research"))
        self.brief = load("analysis")
        self.group = self.brief["industries"][0]
        self.data = load("disclosures")
        self.reports = self.data["financials"]
        self.notices = self.data["announcements"]

    def analyze(self):
        return analyze(self.selection, self.brief, data=self.data)

    def test_matched_period_changes_and_traceable_scenarios(self):
        before = deepcopy((self.selection, self.brief, self.data))
        out = self.analyze()
        self.assertEqual(before, (self.selection, self.brief, self.data))
        self.assertEqual(out["evidence_through"], "2025-01-08")
        self.assertEqual(out["selection"]["run_sha256"], self.selection["run_sha256"])
        self.assertEqual([c["symbol"] for c in out["companies"]], [A, B])
        a, b = out["companies"]
        self.assertEqual(a["financials"]["metrics"], {
            "profit_yoy_pct": 15, "revenue_yoy_pct": 10, "eps_yoy_pct": 15, "roe_change_pp": -0.5})
        self.assertEqual(set(a["financials"]["evidence"]), {CURRENT, PREVIOUS})
        self.assertEqual(a["financials"]["evidence"][CURRENT]["notice_date"], "2024-10-30")
        self.assertEqual(a["industry"]["comparisons"]["profit_yoy_pct"], {"median": 10, "spread_pp": 5})
        self.assertTrue(a["industry"]["counterevidence"])
        self.assertEqual(a["valuation"]["scenarios"][1]["value_per_share"], 2.295)
        self.assertEqual(a["status"], "review_required")
        self.assertEqual(b["status"], "conflict")
        self.assertEqual(len(b["conflicts"]), 2)
        self.assertIsNone(b["valuation"])
        self.assertNotIn("eps_yoy_pct", b["financials"]["metrics"])
        with localcontext() as ctx:
            ctx.prec = 5
            self.assertEqual(self.analyze(), out)

    def test_no_lookahead_from_revisions_supplemental_sources_or_same_day_events(self):
        for key in ("notice_date", "update_date", "as_of"):
            with patch.dict(self.reports[A][CURRENT], {key: "2025-01-10"}):
                a = self.analyze()["companies"][0]
                self.assertFalse(a["financials"]["metrics"])
                self.assertIsNone(a["valuation"])
                self.assertTrue(a["gaps"])
        with patch.dict(self.reports[A][CURRENT], {"as_of": AS_OF, "notice_date": AS_OF}):
            self.assertNotIn(CURRENT, self.analyze()["companies"][0]["financials"]["evidence"])
        for source in (self.group["source"], self.brief["checks"][0]["source"]):
            with patch.dict(source, {"date": AS_OF}), self.assertRaises(ValueError):
                self.analyze()
        self.brief["valuations"][A]["sources"]["facts"]["date"] = AS_OF
        self.notices[A]["data"][0]["date"] = AS_OF
        a = self.analyze()["companies"][0]
        self.assertIsNone(a["valuation"])
        self.assertEqual(a["disclosures"]["events"], [])
        self.assertEqual(a["status"], "partial")

    def test_later_follow_up_does_not_change_selection(self):
        original = self.analyze()
        self.brief["as_of"] = "2025-01-16"
        for raw in self.notices.values():
            raw["end"] = "2025-01-15"
        self.reports[A][CURRENT]["as_of"] = "2025-01-15"
        self.reports[A][CURRENT]["update_date"] = "2025-01-15"
        follow_up = self.analyze()
        self.assertEqual(original["selection"], follow_up["selection"])
        self.assertNotEqual(original["run_sha256"], follow_up["run_sha256"])
        self.assertIn("跟踪", follow_up["warnings"][-1])
        self.assertEqual(follow_up["companies"][0]["financials"]["evidence"][CURRENT]["update_date"],
                         "2025-01-15")

    def test_comparable_external_checks_use_primary_denominator_without_averaging(self):
        check = self.brief["checks"][0]
        check["value"] = 23_230_000  # exactly 1% above primary
        a = self.analyze()["companies"][0]
        self.assertFalse(a["conflicts"])
        self.assertEqual(a["financials"]["metrics"]["profit_yoy_pct"], 15)
        check["value"] += 1
        a, b = self.analyze()["companies"]
        self.assertIsNone(a["valuation"])
        self.assertEqual(a["status"], "conflict")
        self.assertNotIn("profit_yoy_pct", a["financials"]["metrics"])
        self.assertNotIn("profit_yoy_pct", b["industry"]["comparisons"])
        self.reports[A][CURRENT]["data"]["net_profit_parent"]["value"] = 0
        evidence = self.analyze()["companies"][0]["financials"]["evidence"][CURRENT]
        self.assertIsNone(evidence["checks"]["net_profit_parent"]["difference_pct"])

    def test_rounded_metrics_cannot_hide_revisions(self):
        original = self.analyze()
        self.reports[A][CURRENT]["data"]["net_profit_parent"]["value"] = Decimal("23000000.001")
        revised = self.analyze()
        self.assertEqual(original["companies"][0]["financials"]["metrics"],
                         revised["companies"][0]["financials"]["metrics"])
        self.assertNotEqual(original["run_sha256"], revised["run_sha256"])

    def test_nonpositive_bases_and_missing_fields_remain_gaps(self):
        old = self.reports[A][PREVIOUS]["data"]
        old["net_profit_parent"]["value"] = -1
        old["revenue"]["value"] = 0
        old["weighted_roe_pct"]["value"] = None
        a = self.analyze()["companies"][0]
        self.assertEqual(a["financials"]["metrics"], {"eps_yoy_pct": 15})
        self.assertEqual(a["status"], "partial")
        self.assertTrue(a["financials"]["counterevidence"])

    def test_incomplete_or_mismatched_reports_do_not_remove_a_candidate(self):
        for bad in ({"symbol": B}, {"market": "SZ"}, {"currency": "USD"},
                    {"source": "eastmoney"}, {"period": PREVIOUS}):
            with patch.dict(self.reports[A][CURRENT], bad):
                a, b = self.analyze()["companies"]
                self.assertEqual(a["symbol"], A)
                self.assertIsNone(a["valuation"])
                self.assertEqual(b["industry"]["comparisons"], {})
        del self.reports[B]
        del self.notices[B]
        a, b = self.analyze()["companies"]
        self.assertTrue(a["industry"]["gaps"])
        self.assertTrue(b["disclosures"]["gaps"])
        self.assertEqual(b["financials"]["metrics"], {})

    def test_extra_peers_are_not_candidates_and_no_implicit_sample_reduction(self):
        self.group["members"].append(C)
        self.reports[C] = deepcopy(self.reports[A])
        for report in self.reports[C].values():
            report["symbol"] = C
        self.reports[C][CURRENT]["data"]["revenue"]["value"] = 130_000_000
        out = self.analyze()
        self.assertEqual(list(out["peer_financials"]), [C])
        self.assertEqual(len(out["companies"]), 2)
        sector = out["companies"][0]["industry"]
        self.assertEqual(sector["comparisons"]["revenue_yoy_pct"], {"median": 25, "spread_pp": -15})
        self.reports[C][CURRENT]["data"]["revenue"]["value"] = None
        sector = self.analyze()["companies"][0]["industry"]
        self.assertNotIn("revenue_yoy_pct", sector["comparisons"])
        self.assertIn("profit_yoy_pct", sector["comparisons"])

    def test_correction_stops_model_and_is_never_read_as_a_statement(self):
        self.notices[A]["data"][0]["title"] = "模拟更正公告 PRIVATE"
        result = self.analyze()
        self.assertNotIn("PRIVATE", json.dumps(result))
        a = result["companies"][0]
        self.assertIsNone(a["valuation"])
        self.assertTrue(a["conflicts"])
        self.assertEqual(a["disclosures"]["events"][0]["category"], "correction")

    def test_no_automatic_valuation_or_industry_from_missing_metadata(self):
        for key in ("industries", "checks", "valuations"):
            del self.brief[key]
        a = self.analyze()["companies"][0]
        self.assertIsNone(a["valuation"])
        self.assertTrue(a["industry"]["gaps"])
        self.assertTrue(a["financials"]["metrics"])

    def test_plan_errors_before_any_online_request(self):
        for updates in ({"as_of": "2025-01-01"}, {"event_start": AS_OF}, {"period": "2024-09-23"},
                        {"synthetic": False}, {"period": AS_OF}, {"schema_version": True},
                        {"industries": [self.group, self.group]}, {"valuations": {C: {}}},
                        {"unknown": True}, {"checks": [{**self.brief["checks"][0], "unit": "USD"}]}):
            with self.subTest(keys=list(updates)), self.assertRaises(ValueError):
                analyze(self.selection, {**self.brief, **updates}, data=self.data)
        with self.assertRaisesRegex(ValueError, "合成"):
            analyze(self.selection, self.brief)

    def test_m1_queries_only_needed_symbols_and_periods(self):
        bundle = load("research")
        for history in bundle["histories"].values():
            history["source"] = "tencent"
        selection = screen(load("screen"), bundle)
        self.brief.pop("synthetic")
        for reports in self.reports.values():
            for raw in reports.values():
                raw["source"] = "eastmoney"
        for raw in self.notices.values():
            raw["source"] = "cninfo"
        offline = analyze(selection, self.brief, data=self.data)

        def report(symbol, period, as_of):
            self.assertEqual(as_of, "2025-01-08")
            return self.reports[symbol][period]

        def announcements(symbol, start, end):
            self.assertEqual((start, end), ("2024-10-01", "2025-01-08"))
            return self.notices[symbol]

        with patch.object(market, "get_financials", side_effect=report) as fetch, \
                patch.object(market, "get_announcements", side_effect=announcements) as notices:
            self.assertEqual(offline, analyze(selection, self.brief))
        self.assertEqual((fetch.call_count, notices.call_count), (4, 2))
