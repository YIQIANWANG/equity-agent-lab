"""Exercise the real archive services, their version checks and one atomic rollback."""
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab.workbench import (
    archive_items,
    chains,
    events,
    pools,
    reports,
    theses,
)


class CompanyArchiveTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.clock = patch("equity_agent_lab.workbench.store.now", return_value="2025-02-01T02:30:00+00:00")
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.chat = self.app.state.chat
        self.key = self.chat.create("合成归档")["id"]
        stream = self.chat.session(self.key)
        stream.active = "one"
        stream.emit("delta", "以下是合成研究。")
        stream.emit("delta", "主要判断尚待验证。")
        stream.emit("done", "已完成")
        stream.active = None
        notice = {"text": "董事会决议原件第 1 页", "date": "2025-01-31", "source": "合成公告样本"}
        self.draft = {
            "title": "公司研究", "excerpt": "以下是合成研究。主要判断尚待验证。",
            "symbol": "600001.SH", "hypothesis": "收入结构待观察", "invalid_if": "主要客户流失",
            "support": "需求增长", "opposition": "客户集中", "review_on": "2025-03-05",
            "event": notice, "facts": [dict(notice, kind="originals", state="ok")],
            "chain": {"upstream": "原料", "downstream": "加工", "mechanism": "成本传导", "uncertainty": "采购周期未知"}}

    def save(self, selected, **edits):
        with self.store.atomic() as tx:
            return archive_items.save(tx, self.chat, self.key, "one", "a" * 64, self.draft, set(selected), edits)

    def test_all_selected_reuse_services_preserve_excerpt_and_label_unverified(self):
        edits = {"chain_side": "downstream", "excerpt": "主要判断尚待验证。", "title": "合成报告",
                 "event_text": "检查公告落实进度", "chain_mechanism": "价格传导未核实"}
        keys = self.save(archive_items.KINDS, **edits)
        self.assertEqual(set(keys), archive_items.KINDS)
        report = reports.get_report(self.store, keys["report"])
        thesis = theses.get_thesis(self.store, keys["thesis"])
        event, = events._calendar(self.store, None)["items"]
        link, = chains.get_chain(self.store, keys["chain"])["relations"]
        candidate = pools._current(self.store, keys["pool"])
        self.assertEqual(report["excerpt"], edits["excerpt"])
        self.assertIn(self.draft["event"]["text"], report["source"])
        self.assertEqual(thesis["origin"]["id"], report["id"])
        self.assertEqual(thesis["origin"]["version"], report["version"])
        for side in ("support", "opposition"):
            self.assertEqual(thesis[side], [])
            self.assertIn(self.draft[side], thesis[side + "_gap"])
        self.assertEqual(event["kind"], "catalyst")
        self.assertEqual(event["date"], self.draft["review_on"])
        self.assertEqual(event["text"], edits["event_text"])
        self.assertEqual(event["thesis_id"], thesis["id"])
        self.assertEqual(link["downstream"]["symbol"], self.draft["symbol"])
        self.assertEqual(link["upstream"]["name"], "原料")
        self.assertEqual(link["mechanism"], edits["chain_mechanism"])
        self.assertEqual(link["confidence"], "unverified")
        self.assertEqual(link["thesis_id"], thesis["id"])
        self.assertEqual(candidate["pool"], "research")
        self.assertEqual(candidate["reason"], thesis["hypothesis"])
        self.assertEqual(candidate["invalid_if"], thesis["invalid_if"])
        self.assertEqual(self.save(archive_items.KINDS, **edits), keys)

    def test_can_associate_only_explicitly_matching_verified_evidence(self):
        card = self.draft["facts"][0]
        partial = dict(card, text="区间走势", state="partial")
        self.draft["facts"].append(partial)
        keys = self.save(["report", "thesis"], support=card["text"], opposition=partial["text"])
        thesis = theses.get_thesis(self.store, keys["thesis"])
        self.assertEqual(thesis["support"], [self.draft["event"]])
        self.assertFalse(thesis["opposition"])
        self.assertIn("区间走势", thesis["opposition_gap"])

    def test_chain_and_pool_without_report_or_thesis(self):
        ids = self.save(["chain"], chain_side="upstream", chain_uncertainty="合同不详")
        self.assertEqual(set(ids), {"chain"})
        edge, = chains.get_chain(self.store, ids["chain"])["relations"]
        self.assertEqual(edge["upstream"]["symbol"], self.draft["symbol"])
        self.assertIsNone(edge["thesis_id"])
        self.assertEqual(set(self.save(["pool"])), {"pool"})
        self.assertFalse(self.store.all("reports"))
        self.assertFalse(self.store.all("theses"))

    def test_late_failure_rolls_back_and_rejects_wrong_direction_credentials_or_splicing(self):
        for selected, edits in [(["thesis"], {}), (["report", "event"], {}),
                                (["report"], {"excerpt": "以下是主要判断尚待验证。"}),
                                (["report"], {"title": "研究 600002.SH"}),
                                (["report", "thesis"], {"review_on": "2025-01-31"}),
                                (["report", "thesis"], {"hypothesis": "token: synthetic"}),
                                (["pool"], {"invalid_if": "2024-01-01,12\n2024-01-02,14"}),
                                (["report", "chain"], {}),
                                (["report", "thesis", "chain"], {"chain_side": "other"})]:
            with self.subTest(selected=selected, edits=edits), self.assertRaises(ValueError):
                self.save(selected, **edits)
            for kind in ("reports", "theses", "chains", "events", "pools"):
                self.assertFalse(self.store.all(kind))
