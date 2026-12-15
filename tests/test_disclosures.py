"""Synthetic responses only. Keep network use out of the test suite."""

import json
import unittest
from datetime import date, datetime
from unittest.mock import patch

from equity_agent_lab.market import disclosures
from equity_agent_lab.market.common import SHANGHAI, DataError, Symbol, parse_symbol


SH = parse_symbol("600001")
SZ = parse_symbol("000001")
PERIOD = date(2024, 6, 30)
CUTOFF = date(2024, 8, 31)
ORG = "orgTest01"
MATCHES = [{"code": "600002", "orgId": "unrelated"}, {"code": SH.code, "orgId": ORG}]


def financial_row(**updates):
    return dict({
        "SECUCODE": SH.canonical, "SECURITY_CODE": SH.code, "CURRENCY": "CNY",
        "REPORT_DATE": "2024-06-30 00:00:00", "NOTICE_DATE": "2024-08-28",
        "UPDATE_DATE": "2024-08-31 17:00:00", "TOTALOPERATEREVE": 120,
        "PARENTNETPROFIT": -60, "ROEJQ": -1.2, "EPSJB": 0,
    }, **updates)


def entry(number, day=CUTOFF, **updates):
    return dict({
        "orgId": ORG, "secCode": SH.code, "announcementId": str(number),
        "announcementTime": int(datetime.combine(day, datetime.min.time(), SHANGHAI).timestamp() * 1000),
        "announcementTitle": "甲公司<em>半年报</em>摘要", "adjunctUrl": f"finalpage/{day}/{number}.PDF",
    }, **updates)


def page(rows, total, more=False):
    return {"announcements": rows, "totalAnnouncement": total, "hasMore": more}


@patch.object(disclosures, "fetch_json")
class FinancialTest(unittest.TestCase):
    def test_exact_quarter_and_units(self, fetch):
        fetch.return_value = {"success": True, "result": {"data": [financial_row()]}}
        result = disclosures.financials(SH, PERIOD, CUTOFF)
        self.assertEqual(fetch.call_args.kwargs["params"]["filter"],
                         """(SECUCODE="600001.SH")(REPORT_DATE='2024-06-30')""")
        self.assertEqual(result["notice_date"], "2024-08-28")
        self.assertEqual(result["update_date"], "2024-08-31")
        self.assertIn("修订", result["warnings"][0])
        self.assertEqual(result["data"]["net_profit_parent"]["value"], -60)
        self.assertEqual(result["data"]["basic_eps"]["value"], 0)
        self.assertEqual(result["data"]["weighted_roe_pct"]["value"], -1.2)
        self.assertEqual(result["data"]["weighted_roe_pct"]["unit"], "%")
        json.dumps(result, allow_nan=False)

    def test_does_not_turn_missing_into_zero(self, fetch):
        fetch.return_value = {"success": True, "result": {"data": [financial_row(ROEJQ=None)]}}
        result = disclosures.financials(SH, PERIOD, CUTOFF)
        self.assertIsNone(result["data"]["weighted_roe_pct"]["value"])
        self.assertIn("缺失", result["warnings"][-1])

    def test_invalid_period_never_fetches(self, fetch):
        for period in (date(2024, 5, 31), date(2024, 9, 30)):
            with self.assertRaises(DataError):
                disclosures.financials(SH, period, CUTOFF)
        fetch.assert_not_called()

    def test_wrong_exchange_never_fetches(self, fetch):
        invalid = Symbol(SH.code, "SZ")
        with self.assertRaises(DataError):
            disclosures.financials(invalid, PERIOD, CUTOFF)
        with self.assertRaises(DataError):
            disclosures.announcements(invalid, PERIOD, CUTOFF)
        fetch.assert_not_called()

    def test_reject_mismatch_invalid_and_future_revision(self, fetch):
        for changes in (
            {"SECUCODE": "600001.SZ"}, {"SECURITY_CODE": "600002"}, {"CURRENCY": "USD"},
            {"REPORT_DATE": "2024-03-31"}, {"NOTICE_DATE": None}, {"NOTICE_DATE": "2024-09-01"},
            {"NOTICE_DATE": "2023-06-30"}, {"UPDATE_DATE": "2024-09-02"}, {"UPDATE_DATE": ""},
            {"UPDATE_DATE": "2022-12-31"},
            {"EPSJB": True}, {"TOTALOPERATEREVE": float("nan")}, {"ROEJQ": "bad"},
            {"TOTALOPERATEREVE": None, "PARENTNETPROFIT": None, "ROEJQ": None, "EPSJB": None},
        ):
            fetch.return_value = {"success": True, "result": {"data": [financial_row(**changes)]}}
            with self.subTest(changes=changes), self.assertRaises(DataError):
                disclosures.financials(SH, PERIOD, CUTOFF)

    def test_no_result_duplicate_or_provider_error(self, fetch):
        for response in (
            {"success": False, "code": 9201}, {"success": False, "message": "PRIVATE"},
            {"success": True, "result": None}, {"success": True, "result": {"data": []}},
            {"success": True, "result": {"data": [financial_row(), financial_row()]}},
        ):
            fetch.return_value = response
            with self.assertRaises(DataError) as error:
                disclosures.financials(SH, PERIOD, CUTOFF)
            self.assertNotIn("PRIVATE", str(error.exception))


@patch.object(disclosures, "fetch_json")
class AnnouncementsTest(unittest.TestCase):
    def test_exact_org_inclusive_dates_overlap_and_keyword(self, fetch):
        first = entry(1, PERIOD)
        fetch.side_effect = [MATCHES, page([first, entry(2, announcementTitle="半年计划")], 3, True),
                             page([first, entry(3)], 3)]
        result = disclosures.announcements(SH, PERIOD, CUTOFF, "半年报")
        self.assertEqual(result["pages"], 2)
        self.assertFalse(result["truncated"])
        self.assertEqual([r["id"] for r in result["data"]], ["3", "1"])
        self.assertEqual(result["data"][0]["title"], "甲公司半年报摘要")
        self.assertEqual(result["data"][1]["url"], "https://static.cninfo.com.cn/finalpage/2024-06-30/1.PDF")
        second = fetch.call_args.kwargs["form"]
        self.assertEqual(second["column"], "sse")
        self.assertEqual(second["stock"], f"{SH.code},{ORG}")
        self.assertEqual(second["seDate"], "2024-06-30~2024-08-31")
        self.assertEqual(second["pageNum"], 2)
        self.assertEqual(second["searchkey"], "半年报")
        json.dumps(result, allow_nan=False)

    def test_no_results_and_sz(self, fetch):
        fetch.side_effect = [[{"code": SZ.code, "orgId": "99000001"}], page(None, 0)]
        result = disclosures.announcements(SZ, PERIOD, PERIOD)
        self.assertEqual(fetch.call_args.kwargs["form"]["column"], "szse")
        self.assertTrue(result["warnings"])
        self.assertEqual(result["data"], [])

    def test_does_not_follow_untrusted_url(self, fetch):
        fetch.side_effect = [MATCHES, page([entry(1, adjunctUrl="//untrusted.invalid")], 1)]
        result = disclosures.announcements(SH, PERIOD, CUTOFF)
        self.assertTrue(result["data"][0]["url"].startswith("https://www.cninfo.com.cn/"))
        self.assertEqual(fetch.call_count, 2)

    def test_page_cap_or_no_progress_is_explicit(self, fetch):
        for last_id in (1, 2):
            fetch.side_effect = [MATCHES, page([entry(1)], 4, True), page([entry(last_id)], 4, True)]
            with patch.object(disclosures, "_MAX_PAGES", 2):
                result = disclosures.announcements(SH, PERIOD, CUTOFF)
            self.assertTrue(result["truncated"])
            self.assertTrue(result["warnings"])

    def test_ambiguous_or_unmatched_search(self, fetch):
        for matches in ([], MATCHES[:1], MATCHES + [{"code": SH.code, "orgId": "second"}]):
            fetch.return_value = matches
            with self.assertRaises(DataError):
                disclosures.announcements(SH, PERIOD, CUTOFF)
        self.assertEqual(fetch.call_count, 3)

    def test_bad_or_conflicting_page(self, fetch):
        for response in (
            {}, {"totalAnnouncement": 0, "hasMore": False}, page(None, 1), page([entry(1)], 0),
            page([entry(1, orgId="wrong")], 1), page([entry(1, secCode=SZ.code)], 1),
            page([entry(1, date(2024, 9, 1))], 1), page([entry(1, announcementTime="bad")], 1),
            page([entry(1), entry(1, announcementTitle="冲突")], 2),
            page([entry(1, announcementTitle="")], 1),
        ):
            fetch.side_effect = [MATCHES, response]
            with self.assertRaises(DataError):
                disclosures.announcements(SH, PERIOD, CUTOFF)

    def test_failed_followup_does_not_claim_complete(self, fetch):
        fetch.side_effect = [MATCHES, page([entry(1)], 2, True), DataError("连接失败")]
        with self.assertRaisesRegex(DataError, "连接失败"):
            disclosures.announcements(SH, PERIOD, CUTOFF)

    def test_count_changes_during_pagination(self, fetch):
        fetch.side_effect = [MATCHES, page([entry(1)], 2, True), page([entry(2)], 3)]
        with self.assertRaisesRegex(DataError, "总数"):
            disclosures.announcements(SH, PERIOD, CUTOFF)

    def test_inverted_dates(self, fetch):
        with self.assertRaises(DataError):
            disclosures.announcements(SH, CUTOFF, PERIOD)
        fetch.assert_not_called()
