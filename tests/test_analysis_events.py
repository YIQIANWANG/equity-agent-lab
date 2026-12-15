"""M4 disclosure triage using synthetic M1 index rows only."""

import json
import unittest

from equity_agent_lab.analysis.events import analyze_events

SYMBOL = "600001.SH"
START, END = "2025-01-01", "2025-01-09"
PDF = "https://static.cninfo.com.cn/finalpage"
DETAIL = ("https://www.cninfo.com.cn/new/disclosure/detail?stockCode=600001"
          "&announcementId=1&orgId=demo1&announcementTime=2025-01-09")


def entry(identifier="1", title="甲公司2024年年度报告", day=END):
    return {"id": identifier, "date": day, "title": title, "url": f"{PDF}/{day}/{identifier}.PDF"}


def index(*rows, **overrides):
    return {
        "kind": "announcements", "source": "synthetic", "symbol": SYMBOL, "market": "SH",
        "currency": "CNY", "timezone": "Asia/Shanghai", "org_id": "demo1", "start": START,
        "end": END, "keyword": "", "pages": 1, "truncated": False, "data": list(rows),
        **overrides,
    }


def analyze(payload):
    return analyze_events(payload, symbol=SYMBOL, start=START, end=END)


class EventTests(unittest.TestCase):
    def test_classification_has_verification_and_counterevidence(self):
        for title, category in (
            ("甲公司2024年年度报告", "report"), ("甲公司第三季度报告", "report"),
            ("甲公司 2024 年半年度报告全文", "report"), ("一季报", "report"),
            ("关于延期披露年度报告的公告", "other"), ("半年度报告摘要", "report_summary"),
            ("2024年业绩预告", "forecast"), ("2024年业绩快报", "preliminary"),
            ("业绩预告修正公告", "correction"), ("年度报告摘要（更正后）", "correction"),
            ("2024年年度报告（修订版）", "correction"), ("公司章程（修订版）", "other"),
            ("2024年年度权益分派实施公告", "dividend"), ("关于不进行利润分配的公告", "dividend"),
            ("重大仲裁事项进展公告", "litigation"), ("诉讼终结公告", "litigation"),
            ("关于诉讼立案的公告", "litigation"), ("收到立案告知书的公告", "regulatory"),
            ("关于年报问询函的回复", "regulatory"), ("关于签订三方监管协议的公告", "other"),
        ):
            with self.subTest(title=title):
                report = analyze(index(entry(title=title)))
                event, = report["events"]
                self.assertEqual(event["category"], category)
                self.assertEqual(bool(report["conflicts"]), category == "correction")
                for key in ("impact", "check", "counterevidence"):
                    self.assertTrue(event[key])

    def test_inclusive_sorted_and_only_whitelisted_evidence_survives(self):
        first = entry("2", "PRIVATE 业绩快报", START)
        last = dict(entry(title="PRIVATE 更正公告"), url=DETAIL, body="PRIVATE")
        payload = index(first, last, source="cninfo", warnings=["PRIVATE"], raw="PRIVATE")
        result = analyze(payload)
        self.assertEqual(result, analyze(index(last, first, source="cninfo", warnings=["PRIVATE"])))
        self.assertEqual([r["date"] for r in result["events"]], [END, START])
        self.assertEqual([r["url"] for r in result["events"]], [DETAIL, first["url"]])
        self.assertEqual(set(result["events"][0]),
                         {"date", "id", "url", "category", "impact", "check", "counterevidence"})
        self.assertNotIn("PRIVATE", json.dumps(result, ensure_ascii=False))
        self.assertEqual(payload["data"], [first, last])

    def test_incomplete_indices_keep_usable_evidence_and_disclose_gaps(self):
        self.assertTrue(analyze(index())["gaps"])
        result = analyze(index(entry(), truncated=True, keyword="年度报告"))
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["events"]), 1)
        self.assertTrue(any("截断" in message for message in result["gaps"]))
        self.assertTrue(any("关键词" in message for message in result["gaps"]))
        with self.assertRaisesRegex(ValueError, "检索条件"):
            analyze(index(entry(), keyword="诉讼"))

    def test_index_contract_and_dates(self):
        for field, invalid in (
            ("kind", "history"), ("symbol", "000001.SZ"), ("market", "SZ"), ("currency", "USD"),
            ("timezone", "UTC"), ("source", "PRIVATE"), ("org_id", "x&y"), ("start", END),
            ("end", START), ("keyword", None), ("pages", False), ("pages", 0), ("truncated", 0),
            ("data", None), ("data", [None]),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError) as error:
                analyze(index(**{field: invalid}))
            self.assertNotIn("PRIVATE", str(error.exception))
        for first, last in ((END, START), ("2025-02-30", "2025-03-01")):
            with self.assertRaises(ValueError):
                analyze_events(index(start=first, end=last), symbol=SYMBOL, start=first, end=last)

    def test_reject_inconsistent_ids_dates_and_untrusted_links_without_echoes(self):
        for rows in (
            [entry(), entry()], [entry(), entry(title="更正")], [entry("PRIVATE")],
            [entry(day="2024-12-31")], [entry(day="2025-01-10")], [entry(day="2025-01-32")],
            [entry(title="  ")], [entry(title=None)],
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError) as error:
                analyze(index(*rows))
            self.assertNotIn("PRIVATE", str(error.exception))
        for url in (None, f"{PDF}/{END}/2.pdf", f"{PDF}/2025-02-31/1.PDF",
                    f"{PDF}/{END}/1.PDF?token=PRIVATE", "https://cninfo.com.cn.evil.invalid/PRIVATE",
                    DETAIL + "&extra=PRIVATE", DETAIL.replace("demo1", "demo2"),
                    DETAIL.replace("600001", "600002"), DETAIL.replace(END, START)):
            with self.subTest(url=url), self.assertRaises(ValueError) as error:
                analyze(index(dict(entry(), url=url)))
            self.assertNotIn("PRIVATE", str(error.exception))
