"""Due-date attribution, evidence visibility and immutable HTTP archives."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from lab_case import ServiceCase
from review_fixture import review_reply

from equity_agent_lab import market
from equity_agent_lab.workbench import context, models, paper, store
from equity_agent_lab.workbench.retrospectives import _key

BASE = "retrospectives"
SAMPLES = Path(__file__).resolve().parent / "fixtures"


class Retrospectives(ServiceCase):
    def mock(self, obj, name, **kwargs):
        item = patch.object(obj, name, **kwargs)
        self.addCleanup(item.stop)
        return item.start()

    def at(self, local):
        now = datetime.fromisoformat(local).replace(tzinfo=market.SHANGHAI)
        self.clock.return_value = now.isoformat()
        return now

    def setUp(self):
        self.clock = self.mock(store, "now")
        self.at("2025-01-06T07:00")
        super().setUp()
        self.stock = json.loads((SAMPLES / "backtest.json").read_text())
        self.index = json.loads((SAMPLES / "component-index.json").read_text())
        self.stock["source"] = "tencent"
        self.index["source"] = "csindex"
        days = {date.fromisoformat(r["date"]) for r in self.stock["data"]}
        self.calendar = self.mock(market, "trading_days", return_value=days)
        self.history = self.mock(market, "get_history", return_value=self.stock)
        self.benchmark = self.mock(market, "get_benchmark", return_value=self.index)
        self.mock(market.common, "urlopen", side_effect=AssertionError("unexpected network access"))
        self.account = paper.activate(self.store, self.ids[1], "600001", now=self.at("2025-01-06T08:00"))
        stock = self.post("watch", symbol="600001.SH", reason="跟踪新合同", metrics=["price"], invalid_if="流失")
        self.thesis = {"request_id": str(uuid4()), "title": "收入结构改善", "hypothesis": "新客户将降低收入集中度",
                       "invalid_if": "大客户占比上升", "review_on": "2025-01-17", "authorized": True,
                       "support": [{"text": "签约数量增加", "source": "合同公告", "date": "2025-01-02"}],
                       "opposition": [], "opposition_gap": "缺少分部数据",
                       "origin": {"kind": "watch", "id": stock["id"], "version": 1}}
        self.at("2025-01-06T09:00")
        self.original = self.post("theses", **self.thesis)
        self.key = self.original["id"]
        self.at("2025-01-17T16:00")

    def get(self, path, expected=200):
        response = self.api.get("/api/" + path)
        self.assertEqual(response.status_code, expected, response.text)
        return response.json()

    def post(self, path, expected=200, **body):
        response = self.api.post("/api/" + path, json=body)
        self.assertEqual(response.status_code, expected, response.text)
        return response.json()

    def draft(self, key=None):
        return self.get(BASE + "/draft/" + (key or self.key))

    def body(self, key=None, **changes):
        draft = self.draft(key)
        return dict({"thesis_id": draft["basis"]["id"], "draft_id": draft["draft_id"],
                     "symbol": draft["basis"]["symbol"], "comparison_gap": "暂缺可核对数据",
                     "judgment": "refuted", "outcome": "头部客户占比上升", "date": "2025-01-17",
                     "source": "合成季报第八页", "execution": "unfilled", "execution_note": "未能按计划建仓",
                     "limit": "price_limit", "unfilled_reason": "当日触及涨停", "lesson": "拆分客户数和收入贡献",
                     "authorized": True}, **changes)

    def preview(self, **changes):
        args = {"thesis_id": self.key, "symbol": "600001.SH"}
        return self.post(BASE + "/preview", **dict(args, **changes))

    def decision(self, note):
        chat = self.app.state.chat
        if not chat.catalog.routes:
            chat.catalog._register(models.FileModel(provider="fixture", model="offline"), "file")

        async def run(prompt, resume, emit, approve):
            emit("delta", review_reply(prompt.splitlines()[0].split("：")[1]))

        chat.run = run
        item = self.post("reviews", request_id=str(uuid4()), model_id=next(iter(chat.catalog.routes)),
                         authorized=True, thesis_id=self.key)
        path = "reviews/" + item["id"]
        for _ in range(100):
            item = self.get(path)
            if item["status"] == "ready":
                break
            time.sleep(.01)
        return self.post(path + "/confirm", decision="defer", note=note, authorized=True, digest=item["digest"])

    def test_calendar_completion_is_version_specific_and_visible_only_after_saving(self):
        def completion(query=""):
            return {t["id"]: t["retrospective_id"] for t in self.get("events" + query)["theses"]}

        revised = self.post("theses", **dict(self.thesis, previous_id=self.key, title="修订判断"))["id"]
        unseen = {self.key: None, revised: None}
        self.assertEqual(completion(), unseen)
        self.at("2025-01-18T00:00")
        saved = self.post(BASE, **self.body())
        self.assertEqual(completion(), {self.key: saved["id"], revised: None})
        self.assertEqual(completion("?as_of=2025-01-17"), unseen)
        self.assertEqual(completion("?as_of=2025-01-18"), completion())
        self.assertEqual(self.get("calendar")["items"][0]["status"], "late")
        self.at("2025-01-17T23:59:59")
        self.assertEqual(completion(), unseen)

    def test_draft_filters_postdated_backfills_plans_and_different_versions(self):
        revised = self.post("theses", **dict(self.thesis, previous_id=self.key, title="修订判断"))

        def event(text, key=None, **changes):
            data = {"thesis_id": key or self.key, "text": text, "kind": "opposition",
                    "date": "2025-01-17", "source": "核对记录", "authorized": True}
            self.post("events", **dict(data, **changes))

        event("新版反证", revised["id"])
        event("尚未核对的计划", kind="catalyst")
        event("过往证据", date="2025-01-03")
        event("期内反证")
        self.decision("本期风险")
        self.at("2025-01-18T00:00")
        event("次日补录的反证")
        self.decision("次日决定")
        draft = self.draft()
        self.assertFalse(draft["basis"]["latest"])
        self.assertEqual([e["text"] for e in draft["events"]], ["期内反证"])
        self.assertEqual([r["note"] for r in draft["reviews"]], ["本期风险"])
        saved = self.post(BASE, **self.body())
        self.assertEqual(saved["basis"], draft["basis"])
        self.assertEqual(saved["reviews"], draft["reviews"])
        self.assertEqual(self.get(BASE)["items"][0]["thesis_id"], self.key)
        self.assertEqual(self.get(BASE)["theses"][0]["id"], revised["id"])
        self.assertIsNone(saved["performance"])
        self.calendar.assert_not_called()

    def test_shanghai_due_date_and_result_window(self):
        self.at("2025-01-16T23:59:59")
        self.assertEqual(self.get(BASE)["items"], [])
        self.get(BASE + "/draft/" + self.key, 409)
        self.preview(expected=409)
        self.at("2025-01-17T00:00")
        self.assertEqual(self.draft()["today"], "2025-01-17")
        self.preview(expected=400)
        for date_text in ["2025-01-05", "2025-01-18", "2025-02-29"]:
            self.post(BASE, 400, **self.body(date=date_text))
        self.calendar.assert_not_called()
        saved = self.post(BASE, **self.body())
        self.at("2025-01-16T23:59:59")
        self.assertEqual(self.get(BASE)["items"], [])
        self.get(BASE + "/" + saved["id"], 409)
        self.post("sessions", 409, title="未来", context={"kind": "retrospective", "id": saved["id"]})

    def test_rejects_test_prices_even_when_both_providers_agree(self):
        self.stock["source"] = self.index["source"] = "synthetic"
        self.preview(expected=400)
        self.assertEqual(self.store.all(BASE), [])

    def test_price_and_paper_recomputed_once_then_reopened_offline(self):
        account = paper.advance(self.store, self.account["id"], now=self.at("2025-01-17T16:00"))
        draft = self.draft()
        self.assertEqual(draft["papers"][0]["id"], account["id"])
        preview = self.preview(paper_id=account["id"])
        self.assertEqual(self.store.all(BASE), [])
        self.assertEqual(preview["paper"]["filled"], 2)
        self.assertEqual(preview["performance"]["excess_pp"], .71236)
        body = self.body(paper_id=account["id"], preview_id=preview["preview_id"], comparison_gap="")
        saved = self.post(BASE, **body)
        self.assertEqual(saved["paper"], preview["paper"])
        self.assertEqual(saved["performance"], preview["performance"])
        self.assertEqual(saved["execution"], "unfilled")
        self.assertEqual(saved["judgment"], "refuted")
        self.assertEqual(self.store.get("paper", account["id"]), account)
        self.assertEqual(self.benchmark.call_count, 2)
        self.calendar.side_effect = AssertionError("archive reopened online")
        self.assertEqual(self.post(BASE, **body), saved)
        self.assertEqual(self.get(BASE + "/" + saved["id"]), saved)
        row = str(self.store.all(BASE))
        for key in ("volume_lots", "curve", "orders", "cash_after", "initial_cash", "signals_by_day"):
            self.assertNotIn(key, row)
        self.assertFalse((self.root / "data/results").exists())

    def test_changed_prices_different_stock_and_future_account_are_never_saved(self):
        self.preview(symbol="600036.SH", expected=400)
        self.calendar.assert_not_called()
        preview = self.preview()
        body = self.body(preview_id=preview["preview_id"], comparison_gap="")
        self.index["data"][3]["close"] += 1
        self.post(BASE, 409, **body)
        self.index["data"][3]["close"] -= 1
        self.history.side_effect = RuntimeError("private-response")
        self.assertNotIn("private-response", str(self.post(BASE, 400, **body)))
        self.history.side_effect = None
        self.preview(expected=400, paper_id=self.account["id"])
        self.assertEqual(self.store.all(BASE), [])

    def test_report_has_no_implied_ticker_or_account_binding(self):
        async def run(message, resume, emit, approve):
            emit("delta", "合同数量不能代表收入占比")

        self.at("2025-01-06T10:00")
        self.app.state.chat.run = run
        sid = self.post("sessions", title="600036.SH 行业分析")["id"]
        self.post("sessions/" + sid + "/turns", request_id="first", message="核对")
        self.api.get("/api/sessions/" + sid + "/events").raise_for_status()
        report = self.post("reports", session_id=sid, turn="first", title="600036.SH 合成报告",
                           excerpt="合同数量不能代表收入占比", evidence_date="2025-01-03",
                           source="合成公告", authorized=True)
        origin = {"kind": "report", "id": report["id"], "version": 1}
        thesis = self.post("theses", **dict(self.thesis, origin=origin, request_id=str(uuid4())))
        key = thesis["id"]
        self.at("2025-01-17T16:00")
        draft = self.draft(key)
        self.assertIsNone(draft["basis"]["symbol"])
        self.assertEqual(draft["papers"], [])
        self.preview(thesis_id=key, symbol=None, expected=400)
        self.preview(thesis_id=key, paper_id=self.account["id"], expected=400)
        self.post(BASE, 400, **self.body(key, symbol="600001.SH"))
        self.calendar.assert_not_called()
        preview = self.preview(thesis_id=key)
        saved = self.post(BASE, **self.body(key, symbol="600001.SH", preview_id=preview["preview_id"],
                                           comparison_gap=""))
        self.assertEqual(saved["symbol"], "600001.SH")
        self.assertIsNone(saved["basis"]["symbol"])
        self.assertNotIn("合同数量不能代表收入占比", str(saved))

    def test_new_confirmation_during_data_refresh_invalidates_the_draft(self):
        preview = self.preview()
        body = self.body(preview_id=preview["preview_id"], comparison_gap="")

        def changed(*args, **kwargs):
            self.decision("重新核对后再下结论")
            return self.index

        self.benchmark.side_effect = changed
        self.post(BASE, 409, **body)
        self.assertEqual(self.store.all(BASE), [])
        self.assertNotEqual(self.draft()["draft_id"], body["draft_id"])

    def test_no_plan_missing_evidence_invalid_fields_and_authorization(self):
        body = self.body()
        self.assertEqual(self.api.post("/api/" + BASE, json=body, headers={"X-Lab-Token": ""}).status_code, 403)
        for status, changes in [(400, {"authorized": False}), (422, {"authorized": 1}),
                                (422, {"performance": {"stock_pct": 10}}), (422, {"updated": "2025-01-17"}),
                                (400, {"source": "密码：private-fixture"}), (400, {"outcome": '{"close": 8}'}),
                                (400, {"limit": "none"}), (400, {"unfilled_reason": ""}),
                                (400, {"execution": "no_plan"}), (400, {"comparison_gap": ""}),
                                (400, {"symbol": "600036.SH"}), (400, {"paper_id": self.account["id"]}),
                                (400, {"preview_id": "0" * 64}), (409, {"draft_id": "0" * 64})]:
            with self.subTest(fields=list(changes)):
                response = self.post(BASE, status, **dict(body, **changes))
                self.assertNotIn("private-fixture", str(response))
        self.calendar.assert_not_called()
        self.assertEqual(self.store.all(BASE), [])
        saved = self.post(BASE, **self.body(execution="no_plan", limit="none", unfilled_reason="",
                                           judgment="unclear", execution_note="只观察"))
        self.assertEqual(saved["execution"], "no_plan")

    def test_draft_drift_and_frozen_decisions_in_chat(self):
        before = self.body()
        self.decision("需关注回款")
        self.post(BASE, 409, **before)
        body = self.body()
        saved = self.post(BASE, **body)
        session = self.post("sessions", title="讨论", context={"kind": "retrospective", "id": saved["id"]})
        self.assertEqual(session["role"], "chat")
        ref = session["context"]
        original = context.prompt(self.store, ref, "复核")
        self.decision("之后确认")
        self.post("theses", **dict(self.thesis, previous_id=self.key, title="修订判断"))
        self.assertEqual(context.prompt(store.Store(self.root), ref, "复核"), original)
        self.assertEqual(self.post(BASE, **body), saved)
        self.assertIn("需关注回款", original)
        self.assertNotIn("之后确认", original)
        row = self.store.get(BASE, saved["id"])
        self.store.put(BASE, row["id"], dict(row, lesson="伪造结论"), rev=row["rev"])
        self.get(BASE + "/" + row["id"], 400)
        with self.assertRaises(ValueError):
            context.prompt(self.store, ref, "复核")

    def test_racing_confirmations_preserve_one_immutable_case(self):
        body = self.body()
        gate = Barrier(8)

        def submit(n):
            gate.wait(timeout=5)
            return self.api.post("/api/" + BASE, json=dict(body, lesson="结论" + str(n % 2)))

        with ThreadPoolExecutor(8) as pool:
            replies = list(pool.map(submit, range(8)))
        self.assertCountEqual([r.status_code for r in replies], [200] * 4 + [409] * 4)
        self.assertEqual(len(self.store.all(BASE)), 1)
        self.assertEqual({r.json()["id"] for r in replies if r.status_code == 200}, {_key(self.key)})

    def test_hidden_sample_does_not_block_review_of_the_same_thesis(self):
        key = _key(self.key)
        old = self.store.put(BASE, key, {"thesis_id": self.key, "performance": {"synthetic": True}})
        ref = {"kind": "retrospective", "id": key}
        self.store.put("sessions", "old", {"title": "样本讨论", "context": ref})
        body = self.body()
        saved = self.post(BASE, **body)
        self.assertEqual(self.post(BASE, **body), saved)
        self.post(BASE, expected=409, **dict(body, lesson="不同的判断"))
        self.assertEqual([row["id"] for row in self.store.all(BASE)], [key])
        with self.assertRaisesRegex(ValueError, "旧样本复盘"):
            context.prompt(self.store, ref, "继续")

        async def answer(*args):
            return None

        self.app.state.chat.run = answer
        self.post("sessions/old/turns", 400, message="继续", request_id="retry")
        self.assertIsNone(self.store.latest_turn("old"))
        current = self.post("sessions", title="新讨论", context=ref)
        self.assertIn("复核", context.prompt(self.store, current["context"], "复核"))
        with self.store.connection() as conn:
            saved, = conn.execute("SELECT body FROM records WHERE kind='legacy-sample:retrospectives' AND id=?", (key,))
        self.assertEqual(json.loads(saved[0]), old)
