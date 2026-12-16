"""Integration checks for the read-only, version-aware research homepage."""
import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

from lab_case import ServiceCase
from review_fixture import review_reply
from equity_agent_lab import market
from equity_agent_lab.workbench import models, store


class Dashboard(ServiceCase):
    def setUp(self):
        clock = patch.object(store, "now", return_value="2025-01-01T00:00:00+00:00")
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        super().setUp()
        network = patch.object(market.common, "urlopen", side_effect=AssertionError("unexpected network"))
        network.start()
        self.addCleanup(network.stop)
        watch = self.post("watch", symbol="600001", reason="不投影原始追踪笔记", metrics=["price"], invalid_if="流失")
        self.origin = dict(kind="watch", id=watch["id"], version=1)

    def at(self, local):
        stamp = datetime.fromisoformat(local).replace(tzinfo=market.SHANGHAI)
        self.clock.return_value = stamp.astimezone(timezone.utc).isoformat()

    def post(self, path, **body):
        response = self.api.post("/api/" + path, json=body)
        response.raise_for_status()
        return response.json()

    def thesis(self, **changes):
        return self.post("theses", **dict(dict(
            request_id=str(uuid4()), origin=self.origin, title="新客户", hypothesis="客户集中度有望下降",
            invalid_if="主要客户占比上升", review_on="2025-01-03", authorized=True,
            support=[dict(text="合成合同增加", source="合成合同", date="2025-01-01")],
            opposition=[], opposition_gap="缺少同业数据"), **changes))

    def event(self, thesis, kind, text, **changes):
        data = dict(thesis_id=thesis["id"], kind=kind, text=text, date="2025-01-01",
                    source="合成公告第 3 页", authorized=True)
        return self.post("events", **dict(data, **changes))["item"]

    def home(self):
        response = self.api.get("/api/dashboard")
        response.raise_for_status()
        return response.json()

    def test_reading_uses_one_snapshot_without_model_network_or_writes(self):
        t = self.thesis()
        self.at("2025-01-03T07:00")
        self.assertEqual(self.api.get("/api/dashboard", headers={"X-Lab-Token": ""}).status_code, 403)
        before = self.store.path.read_bytes()
        with patch.object(self.store, "snapshot", wraps=self.store.snapshot) as snapshot, \
                patch.object(self.store, "get", side_effect=AssertionError("second read")), \
                patch.object(self.app.state.chat, "run", side_effect=AssertionError("model request")):
            data = self.home()
            snapshot.assert_called_once()
        self.assertEqual(before, self.store.path.read_bytes())
        self.assertNotIn("不投影原始追踪笔记", str(data))
        self.assertEqual(data["due"][0]["id"], t["id"])
        self.assertEqual(self.home(), data)
        self.assertFalse((self.root / "results").exists())

    def test_due_uses_latest_visible_version_and_retires_a_completed_case(self):
        first = self.thesis(review_on="2025-01-01")
        due = self.thesis(title="第二项", review_on="2025-01-02")
        self.at("2025-01-02T00:00")
        self.assertEqual([r["id"] for r in self.home()["due"]], [first["id"], due["id"]])
        revised = self.thesis(previous_id=first["id"])
        data = self.home()
        self.assertEqual([r["label"] for r in data["due"]], ["今日到期"])
        self.at("2025-01-03T00:00")
        self.assertEqual([r["id"] for r in self.home()["due"]], [due["id"], revised["id"]])
        draft = self.api.get("/api/retrospectives/draft/" + revised["id"]).json()
        result = self.post("retrospectives", thesis_id=revised["id"], draft_id=draft["draft_id"],
                           symbol="600001.SH", comparison_gap="缺少基准", judgment="refuted", outcome="客户减少",
                           date="2025-01-03", source="合成公告", execution="unfilled", execution_note="未建仓",
                           limit="price_limit", unfilled_reason="触及涨停", lesson="复核收入占比", authorized=True)
        data = self.home()
        self.assertEqual([r["id"] for r in data["due"]], [due["id"]])
        risk, = data["risks"]
        self.assertEqual((risk["id"], risk["thesis_id"]), (result["id"], revised["id"]))
        self.assertIn("判断失败 · 未成交", risk["detail"])
        self.at("2025-01-10T00:00")
        self.assertEqual(self.home()["risks"], [])
        self.at("2025-01-01T23:59:59")
        prior = self.home()
        self.assertEqual([r["id"] for r in prior["due"]], [first["id"]])
        self.assertNotIn(revised["id"], str(prior))
        self.assertNotIn(result["id"], str(prior))

    def test_event_linkage_seven_calendar_days_and_midnight_cutoff(self):
        t = self.thesis()
        plan = self.event(t, "catalyst", "预计披露", date="2025-01-08")
        self.at("2025-01-02T00:00")
        support = self.event(t, "support", "期内材料")
        self.at("2025-01-07T23:59:59.999999")
        self.assertEqual(self.home()["risks"], [])
        self.at("2025-01-08T00:00")
        data = self.home()
        self.assertEqual(data["since"], "2025-01-02")
        self.assertEqual([r["id"] for r in data["changes"]], [support["id"]])
        self.assertEqual([r["id"] for r in data["risks"]], [plan["id"]])
        self.at("2025-01-08T12:00")
        outcome = self.event(t, "opposition", "核对订单下滑", date="2025-01-08", catalyst_id=plan["id"])
        brief = self.post("events/reports", thesis_id=t["id"], authorized=True,
                          event_ids=[r["id"] for r in (plan, support, outcome)])["report"]
        new = self.home()
        self.assertEqual(new["warnings"], [])
        risk, = new["risks"]
        self.assertEqual(risk["id"], outcome["id"])
        self.assertIn("合成公告第 3 页", risk["detail"])
        self.assertEqual({c["id"] for c in new["changes"]}, {brief["id"], support["id"], outcome["id"]})
        self.at("2025-01-08T11:59:59")
        self.assertEqual(self.home()["risks"][0]["id"], plan["id"])
        self.assertNotIn(outcome["text"], str(self.home()))
        self.at("2025-01-09T10:00")
        self.thesis(previous_id=t["id"], review_on="2025-01-10")
        self.assertEqual(self.home()["risks"], [])
        self.assertIn(outcome["id"], str(self.home()["changes"]))

    def test_material_limit_dedup_and_refresh_are_stable_across_unrelated_changes(self):
        t = self.thesis()
        self.at("2025-01-03T08:00")
        for i in range(15):
            self.event(t, "opposition", "反证线索" + str(i))
        data = self.home()
        brief = data["brief"]
        self.assertEqual(len(data["risks"]), 15)
        facts = brief["facts"]
        self.assertEqual(len({(f["kind"], f["id"]) for f in facts}), 8)
        self.assertEqual([f["ref"] for f in facts], ["S" + str(i + 1) for i in range(8)])
        self.assertEqual(facts[0]["section"], "待复核论点")
        self.assertEqual(facts[1]["section"], "风险线索")
        self.at("2025-01-03T12:00")
        self.post("sessions", title="不应带给模型")
        self.assertEqual(self.home()["brief"], brief)
        self.at("2025-01-04T00:00")
        self.assertNotEqual(self.home()["brief"]["digest"], brief["digest"])

    def test_pool_closure_and_reentry_keep_their_own_round(self):
        body = dict(pool="research", symbol="600001.SH", reason="重点客户", invalid_if="项目取消",
                    source="合成公告", authorized=True)
        first = self.post("pools", **body)["item"]
        self.at("2025-01-02T10:00")
        self.post("pools/" + first["id"] + "/close", action="invalidate", reason="需求被取消", authorized=True)
        second = self.post("pools", **body, previous_id=first["id"])["item"]
        data = self.home()
        self.assertEqual([r["id"] for r in data["risks"]], [first["id"]])
        self.assertEqual({r["id"] for r in data["changes"]}, {first["id"], second["id"]})
        self.at("2025-01-01T15:30")
        data = self.home()
        self.assertNotIn("需求被取消", str(data))
        self.assertEqual([r["label"] for r in data["changes"]], ["新入池"])

    def test_review_waiting_confirmation_and_human_decision_link_back_to_the_thesis(self):
        t = self.thesis()
        chat = self.app.state.chat
        chat.catalog._register(models.FileModel(provider="fixture", model="offline"), "file")

        async def run(prompt, resume, emit, approve):
            emit("delta", review_reply(prompt.splitlines()[0].split("：")[1]))

        chat.run = run
        item = self.post("reviews", thesis_id=t["id"], request_id=str(uuid4()), authorized=True,
                         model_id=next(iter(chat.catalog.routes)))
        path = "reviews/" + item["id"]
        for _ in range(100):
            response = self.api.get("/api/" + path).json()
            if response["status"] == "ready":
                break
            time.sleep(.01)
        risk, = self.home()["risks"]
        self.assertEqual((risk["label"], risk["thesis_id"]), ("评审待确认", t["id"]))
        self.post(path + "/confirm", decision="defer", note="核实回款日", digest=response["digest"], authorized=True)
        risk, = self.home()["risks"]
        self.assertEqual((risk["label"], risk["id"]), ("暂缓判断", item["id"]))
        self.assertNotIn("存量风险", str(self.home()))
        self.assertIn("核实回款日", risk["detail"])

    def test_formatted_text_must_pass_validation_before_a_thesis_is_visible(self):
        good = self.thesis(review_on="2025-01-01")
        for fields in (dict(title="企业的增长密码是"), dict(hypothesis="确认 API  Key=fixture 变化")):
            previous = self.thesis(review_on="2025-01-01")
            self.thesis(previous_id=previous["id"], review_on="2025-01-01", **fields)
            data = self.home()
            self.assertEqual([r["id"] for r in data["due"]], [good["id"]])
            self.assertTrue(any("论点" in w for w in data["warnings"]))
            self.assertNotIn("fixture", str(data))
            self.assertNotIn("增长密码", str(data))

    def test_damage_does_not_reactivate_an_old_thesis_or_leak_private_text(self):
        earlier = self.thesis(review_on="2025-01-01")
        newer = self.thesis(previous_id=earlier["id"])
        other = self.thesis(title="另一论点", review_on="2025-01-01")
        event = self.event(other, "support", "原始证据")
        with closing(sqlite3.connect(self.store.path)) as conn, conn:
            conn.execute("UPDATE records SET body=? WHERE kind='theses' AND id=?",
                         (json.dumps(dict(newer, hypothesis="private-fixture")), newer["id"]))
            conn.execute("UPDATE records SET body='private-broken' WHERE kind='events' AND id=?", (event["id"],))
        with self.assertRaises(ValueError):
            self.store.snapshot("events")
        data = self.home()
        self.assertEqual([r["id"] for r in data["due"]], [other["id"]])
        self.assertNotIn("private-", str(data))
        self.assertTrue(any("事件" in w for w in data["warnings"]))
        self.assertTrue(any("论点" in w for w in data["warnings"]))
