"""Only explicitly selected final documents cross the Desktop/workbench boundary."""
import io
import json
import os
import sqlite3
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab.workbench import reports, shared_reports
from equity_agent_lab.workbench.store import Store


class SharedReportTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.project = self.root
        self.source = Path("data/reports/研究.md")
        self.file = self.project / self.source
        self.file.parent.mkdir()
        self.text = "## 研究结论\n\n**利润率**仍需核对。\n"
        self.file.write_text(self.text, encoding="utf-8")
        self.save = ["save", str(self.source), "--title", "合成研究", "--summary", "仍需核对",
                     "--source", "合成公告第 2 页", "--evidence-date", "2025-01-17",
                     "--symbol", "600519", "--authorized"]

    def cli(self, *args):
        output = io.StringIO()
        with patch.object(shared_reports, "ROOT", self.project), \
                patch.object(Path, "cwd", return_value=self.project), redirect_stdout(output):
            shared_reports.main(args)
        return json.loads(output.getvalue())

    def reject(self, *args):
        error = io.StringIO()
        with redirect_stderr(error), self.assertRaises(SystemExit) as failure:
            self.cli(*args)
        message = str(failure.exception) + error.getvalue()
        self.assertNotIn("private", message)
        self.assertNotIn(str(self.project), message)
        return message

    def test_desktop_document_is_visible_without_restart_and_retry_is_immutable(self):
        first = self.cli(*self.save)
        self.assertEqual(first["symbol"], "600519.SH")
        retry = self.save[:-2] + ["sh600519", "--authorized"]
        self.assertEqual(self.cli(*retry), first)
        self.assertEqual(self.cli("list"), [first])
        row, = self.api.get("/api/reports").raise_for_status().json()
        self.assertEqual(row["id"], first["id"])
        self.assertEqual(row["excerpt"], self.text)
        self.assertEqual(row["summary"], "仍需核对")
        self.assertIsNone(row["session_id"])
        self.assertFalse(row["deleted"])
        self.assertNotIn(str(self.source), json.dumps(row, ensure_ascii=False))
        self.file.write_text("更正后的结论", encoding="utf-8")
        second = self.cli(*self.save)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(self.cli("show", first["id"])["excerpt"], self.text)
        self.assertEqual(len(self.api.get("/api/reports").json()), 2)
        self.assertFalse(self.store.all("sessions"))

    def test_legacy_private_title_does_not_break_other_report_listings(self):
        clean = self.cli(*self.save)
        with patch.object(reports, "check_research_text"):
            legacy = reports.create_document(self.store, request_id="legacy", title="报告 ~/private/1",
                                             source="合成材料", evidence_date="2025-01-17",
                                             summary="简评", excerpt="旧版结论")
        before = self.store.path.read_bytes()
        self.assertEqual(self.cli("list"), [clean])
        for command in ("show", "export"):
            self.assertIn("私人路径", self.reject(command, legacy["id"]))
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_legacy_graph_paths_do_not_cross_the_desktop_boundary(self):
        edge = {"from_name": "甲", "to_name": "乙", "relation": r"C:\Users\private\notes",
                "evidence": "有待核实", "inferred": True}
        with patch.object(reports, "check_research_text"):
            row = reports.create_document(self.store, request_id="graph", title="图示", summary="简评",
                                          source="合成材料", evidence_date="2025-01-17",
                                          excerpt="正文", graph={"edges": [edge]})
        self.assertEqual(self.cli("list")[0]["id"], row["id"])
        for action in ("show", "export"):
            self.assertIn("私人路径", self.reject(action, row["id"]))
        self.assertEqual(list(self.file.parent.iterdir()), [self.file])
        self.assertEqual(reports.get_report(self.store, row["id"])["graph"], row["graph"])

    def test_archive_is_readable_without_chat_context_and_export_never_overwrites(self):
        async def answer(message, resume, emit, approve):
            emit("delta", "private 提示。归档原文")

        self.app.state.chat.run = answer
        session = self.api.post("/api/sessions", json={"title": "private"}).json()["id"]
        path = "/api/sessions/" + session
        self.api.post(path + "/turns", json={"request_id": "private", "message": "private"}).raise_for_status()
        self.api.get(path + "/events").raise_for_status()
        body = {"session_id": session, "turn": "private", "title": "旧报告", "authorized": True,
                    "excerpt": "归档原文", "source": "合成材料", "evidence_date": "2025-01-17"}
        key = self.api.post("/api/reports", json=body).raise_for_status().json()["id"]
        before = self.store.path.read_bytes()
        index, = self.cli("list")
        self.assertNotIn("excerpt", index)
        detail = self.cli("show", key)
        self.assertEqual(detail["excerpt"], body["excerpt"])
        self.assertFalse({"context", "session_id", "turn"} & detail.keys())
        exported = self.cli("export", key)
        self.assertEqual(exported, {"id": key, "path": f"data/reports/{key}.md"})
        target = self.project / exported["path"]
        text = target.read_text(encoding="utf-8")
        for field in ("title", "excerpt", "evidence_date", "source"):
            self.assertIn(body[field], text)
        self.assertNotIn("private", str((index, detail, text)))
        self.assertNotIn(session, text)
        self.assertEqual(target.stat().st_mode & 0o077, 0)
        before_stat = target.stat()
        self.assertEqual(self.cli("export", key), exported)
        self.assertTrue(os.path.samestat(before_stat, target.stat()))
        target.write_text("保留人工修改", encoding="utf-8")
        self.assertIn("已保留", self.reject("export", key))
        self.assertEqual(target.read_text(encoding="utf-8"), "保留人工修改")
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_graph_and_summary_survive_export_but_damaged_versions_are_refused(self):
        edge = {"from_name": "甲", "to_name": "乙", "relation": "供需", "evidence": "有待核实", "inferred": True}
        row = reports.create_document(self.store, request_id="source", title="图示", summary="简评在此",
                                      source="合成材料", evidence_date="2025-01-17",
                                      excerpt="正文", graph={"edges": [edge]})
        key = row["id"]
        self.assertEqual(self.cli("show", key)["graph"], row["graph"])
        path = self.project / self.cli("export", key)["path"]
        text = path.read_text(encoding="utf-8")
        for item in ("简评在此", "甲 → 乙", "推断", "有待核实"):
            self.assertIn(item, text)
        self.store.put("reports", key, dict(row, excerpt="private"), rev=1)
        for args in (["show", key], ["list"], ["export", key]):
            self.assertIn("指纹", self.reject(*args))
        self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_corrupt_lookup_cannot_return_a_different_trashed_document(self):
        key = self.cli(*self.save)["id"]
        self.api.post(f"/api/reports/{key}/status", json={"deleted": True}).raise_for_status()
        wrong = "a" * 64
        with self.store.connection() as conn:
            conn.execute("INSERT INTO records SELECT kind, ?, rev, updated, body FROM records "
                         "WHERE kind='reports' AND id=?", (wrong, key))
        for action in ("show", "export"):
            self.assertIn("编号不一致", self.reject(action, wrong))
        self.assertFalse((self.file.parent / (wrong + ".md")).exists())

    def test_trash_and_purge_block_read_export_and_save_retry(self):
        key = self.cli(*self.save)["id"]
        status = f"/api/reports/{key}/status"
        for purge in (False, True):
            self.api.post(status, json={"deleted": True}).raise_for_status()
            if purge:
                plan = self.api.post("/api/reports/trash/preview", json={"ids": [key]}).json()
                self.api.post("/api/reports/trash/purge", json={
                    "ids": [key], "approval": plan["approval"], "confirmed": True}).raise_for_status()
            self.assertEqual(self.cli("list"), [])
            for args in (["show", key], ["export", key], self.save):
                self.assertIn("彻底删除" if purge else "回收站", self.reject(*args))
            self.assertEqual(list(self.file.parent.iterdir()), [self.file])
            if not purge:
                self.api.post(status, json={"deleted": False}).raise_for_status()
                self.assertEqual(self.cli(*self.save)["id"], key)
        self.assertEqual(self.file.read_text(encoding="utf-8"), self.text)
        self.assertFalse(self.store.all("reports"))

    def test_read_only_fresh_checkout_and_first_save_without_service(self):
        self.project = self.root / "独立 #1"
        self.project.mkdir()
        self.assertEqual(self.cli("list"), [])
        self.reject("show", "a" * 64)
        self.reject("export", "a" * 64)
        self.assertFalse(list(self.project.iterdir()))
        path = self.project / self.source
        path.parent.mkdir(parents=True)
        path.write_text(self.text, encoding="utf-8")
        first = self.cli(*self.save)
        self.assertEqual(self.cli("list"), [first])
        with Store.read_only(self.project) as store, self.assertRaises(sqlite3.OperationalError):
            store.put("reports", "forbidden", {})
        self.assertEqual(reports.get_active_report(Store(self.project), first["id"])["excerpt"], self.text)

    def test_authorization_and_existing_research_checks_apply_without_echoing_content(self):
        self.reject(*self.save[:-1])
        for index, value in ((3, "密钥：private"), (5, "含有 /Users/private/配置"),
                             (7, "https://example.org/?token=private"), (9, "2999-01-01"), (11, "600519.SZ")):
            args = list(self.save)
            args[index] = value
            self.reject(*args)
        for content in (" ", "日期,收盘价\n2025-01-02,11", "API_KEY=private", "file:///home/private",
                        "字" * 30001 + "private", "字" * 50000):
            self.file.write_text(content, encoding="utf-8")
            self.reject(*self.save)
        self.file.write_bytes(b"\xff")
        self.assertIn("UTF-8", self.reject(*self.save))
        self.assertFalse(self.store.all("reports"))

    def test_single_local_file_only_and_no_redirected_output(self):
        key = self.cli(*self.save)["id"]
        for value in (str(self.file), "data/other.md", "data/reports/../other.md", "data/reports/file.json"):
            self.reject("save", value, *self.save[2:])
        self.reject("export", "../private")
        extra = self.root / "extra.md"
        self.file.rename(extra)
        self.file.symlink_to(extra)
        self.reject(*self.save)
        self.file.unlink()
        os.link(extra, self.file)
        self.reject(*self.save)
        self.file.unlink()
        os.mkfifo(self.file)
        self.reject(*self.save)
        self.file.unlink()
        target = self.file.parent / (key + ".md")
        target.symlink_to(extra)
        self.reject("export", key)
        self.assertEqual(extra.read_text(encoding="utf-8"), self.text)
        target.unlink()
        self.file.parent.rmdir()
        self.file.parent.symlink_to(self.root)
        self.reject("export", key)
        self.reject(*self.save)
        self.assertFalse((self.root / target.name).exists())

    def test_read_and_write_refuse_linked_data_or_database(self):
        other = self.root / "other"
        other.mkdir()
        self.project = other
        (other / "data").symlink_to(self.root / "data")
        self.reject("list")
        self.reject(*self.save)
        (other / "data").unlink()
        path = self.project / self.source
        path.parent.mkdir(parents=True)
        path.write_text(self.text, encoding="utf-8")
        (other / "data/lab.sqlite3").symlink_to(self.store.path)
        self.reject("list")
        self.reject(*self.save)
        self.assertFalse(self.store.all("reports"))

    def test_hard_link_cannot_share_another_projects_database(self):
        key = self.cli(*self.save)["id"]
        original = self.store.path.read_bytes()
        self.project = self.root / "other"
        path = self.project / self.source
        path.parent.mkdir(parents=True)
        path.write_text("不得写入别处", encoding="utf-8")
        link = self.project / "data/lab.sqlite3"
        os.link(self.store.path, link)
        try:
            for args in (["list"], ["show", key], ["export", key], self.save):
                self.assertIn("链接", self.reject(*args))
            with self.assertRaisesRegex(ValueError, "链接"):
                self.store.find("reports", key)  # Already running before the extra link appeared.
            self.assertTrue(link.samefile(self.store.path))
            self.assertEqual(link.read_bytes(), original)
        finally:
            link.unlink()
        self.assertEqual([row["id"] for row in self.store.all("reports")], [key])

    def test_linked_sqlite_sidecars_are_never_opened_or_removed(self):
        self.project = self.root / "standalone"
        path = self.project / self.source
        path.parent.mkdir(parents=True)
        path.write_text(self.text, encoding="utf-8")
        key = self.cli(*self.save)["id"]
        path.write_text("不能发布的新结论", encoding="utf-8")
        store = Store(self.project)
        original = store.path.read_bytes()
        peer = self.root / "keep"
        peer.write_bytes(b"private")
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = store.path.with_name(store.path.name + suffix)
            for make_link in (os.link, os.symlink):
                with self.subTest(suffix=suffix, make_link=make_link.__name__):
                    make_link(peer, sidecar)
                    try:
                        for args in (["list"], ["show", key], ["export", key], self.save):
                            self.assertIn("链接", self.reject(*args))
                        with self.assertRaisesRegex(ValueError, "链接"):
                            store.put("test", "blocked", {})
                        self.assertTrue(sidecar.samefile(peer))
                        self.assertEqual(peer.read_bytes(), b"private")
                        self.assertEqual(store.path.read_bytes(), original)
                    finally:
                        sidecar.unlink()
        with store.connection() as conn:
            self.assertEqual(conn.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            self.assertEqual(self.cli("show", key)["excerpt"], self.text)
            self.assertNotEqual(self.cli(*self.save)["id"], key)
