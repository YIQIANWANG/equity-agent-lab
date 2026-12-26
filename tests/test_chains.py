"""Isolated industry-chain API, bounded paths and frozen research references."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from lab_case import ServiceCase

from equity_agent_lab.workbench import context


def stage(name):
    return {"kind": "stage", "name": name, "symbol": ""}


def company(name, symbol=""):
    return {"kind": "company", "name": name, "symbol": symbol}


def edge(upstream, downstream, **changes):
    row = {"upstream": upstream, "downstream": downstream, "mechanism": "加工成本随采购价变化",
           "source": "合成报告第 2 页", "date": "2025-01-21", "confidence": "inferred",
           "uncertainty": "合同调价周期尚未披露", "thesis_id": None}
    return {**row, **changes}


class ChainTests(ServiceCase):
    def setUp(self):
        super().setUp()
        clock = patch("equity_agent_lab.workbench.store.now", return_value="2025-01-20T16:00:00+00:00")
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.firm = company("样本企业", "sh600001")
        self.part = stage("组装")
        self.link = edge(self.firm, self.part)
        self.body = {"request_id": str(uuid4()), "title": "合成设备链", "scope": "华东设备交付",
                     "previous_id": None, "relations": [self.link], "authorized": True}

    def save(self, **changes):
        result = self.api.post("/api/chains", json={**self.body, **changes})
        result.raise_for_status()
        return result.json()

    def paths(self, query="600001", **params):
        result = self.api.get("/api/chains/paths", params=dict(company=query, **params))
        result.raise_for_status()
        return result.json()

    def test_both_directions_follow_supply_order_and_keep_converging_paths(self):
        raw, prep, other, buyer = company("原料商"), stage("加工"), stage("集成"), company("终端客户")
        chain = self.save(relations=[edge(raw, prep), edge(prep, self.firm), self.link,
                                     edge(self.firm, other), edge(self.part, buyer), edge(other, buyer)])
        self.assertEqual(chain["relations"][1]["downstream"]["symbol"], "600001.SH")
        expected = [("upstream", [1]), ("upstream", [0, 1]), ("downstream", [2]),
                    ("downstream", [3]), ("downstream", [2, 4]), ("downstream", [3, 5])]
        for query in ("600001", "sh600001", "600001.SH", self.firm["name"]):
            data = self.paths(query)
            self.assertFalse(data["truncated"])
            self.assertEqual({p["chain_id"] for p in data["paths"]}, {chain["id"]})
            self.assertCountEqual([(p["direction"], p["steps"]) for p in data["paths"]], expected)
        self.assertEqual(len(self.paths("终端客户")["paths"]), 8)
        for miss in ("样本", "组装"):
            self.assertEqual(self.paths(miss)["paths"], [])

    def test_cycles_stop_at_repeated_nodes_not_repeated_path_prefixes(self):
        b = stage("回收")
        self.save(relations=[self.link, edge(self.part, b), edge(b, self.firm)])
        data = self.paths()
        self.assertFalse(data["truncated"])
        self.assertCountEqual([(p["direction"], p["steps"]) for p in data["paths"]],
                              [("downstream", [0]), ("downstream", [0, 1]),
                               ("upstream", [2]), ("upstream", [1, 2])])

    def test_version_search_never_joins_shared_nodes_across_research_scopes(self):
        first = self.save()
        separate = self.save(request_id=str(uuid4()), title="家具链", scope="家居零售",
                             relations=[edge(self.part, company("家具商"))])
        self.assertEqual(self.paths()["paths"], [{"chain_id": first["id"], "direction": "downstream", "steps": [0]}])
        self.assertEqual(self.paths("家具商")["paths"],
                         [{"chain_id": separate["id"], "direction": "upstream", "steps": [0]}])
        revised = self.save(request_id=str(uuid4()), previous_id=first["id"],
                            relations=[edge(company("另一家企业"), self.part)])
        self.assertEqual(revised["series_id"], first["series_id"])
        self.assertEqual(revised["version"], 2)
        self.assertEqual(self.paths()["paths"], [])
        self.assertEqual(self.paths(version_id=first["id"])["paths"][0]["chain_id"], first["id"])
        self.assertEqual(self.paths(version_id=separate["id"])["paths"], [])
        self.assertEqual(self.paths("另一家企业")["paths"][0]["chain_id"], revised["id"])

    def test_depth_cutoff_is_reported_only_when_a_longer_path_exists(self):
        nodes = [self.firm] + [stage(f"环节{i}") for i in range(7)]
        links = [edge(a, b) for a, b in zip(nodes, nodes[1:])]
        first = self.save(relations=links[:6])
        self.assertFalse(self.paths()["truncated"])
        self.save(request_id=str(uuid4()), previous_id=first["id"], relations=links)
        data = self.paths()
        self.assertTrue(data["truncated"])
        self.assertCountEqual([p["steps"] for p in data["paths"]], [list(range(i)) for i in range(1, 7)])

    def test_dense_graph_caps_paths_without_repeating_them(self):
        # Four complete layers yield 5 + 5 + 15 + 75 paths from just 28 edges.
        nodes, links = [self.firm], []
        for layer, width in enumerate((5, 1, 3, 5)):
            targets = [stage(f"层{layer}环节{i}") for i in range(width)]
            links.extend(edge(a, b) for a in nodes for b in targets)
            nodes = targets
        first = self.save(relations=links)
        exact = self.paths()
        self.assertEqual(len(exact["paths"]), 100)
        self.assertFalse(exact["truncated"])
        self.save(request_id=str(uuid4()), previous_id=first["id"], relations=links + [self.link])
        data = self.paths()
        self.assertTrue(data["truncated"])
        self.assertEqual(len(data["paths"]), 100)
        self.assertEqual(len({tuple(p["steps"]) for p in data["paths"]}), 100)
        self.assertEqual(data, self.paths())

    def test_each_direction_requires_distinct_unambiguous_nodes(self):
        for links in ([edge(self.part, stage("拆解"))], [edge(self.firm, self.firm)],
                      [edge(self.firm, dict(self.part, symbol="000001"))],
                      [edge(company("错误代码", "600001.SZ"), self.part)],
                      [self.link, edge(self.firm, self.part, source="不同证据")],
                      [self.link, edge(self.part, company("同码异名", "600001.SH"))],
                      [self.link, edge(self.part, company("样本企业", "000001.SZ"))]):
            with self.subTest(links=links):
                result = self.api.post("/api/chains", json=dict(self.body, relations=links))
                self.assertIn(result.status_code, (400, 422))
        self.assertEqual(self.store.all("chains"), [])

    def test_authorization_dates_and_evidence_fields(self):
        self.assertEqual(self.api.get("/api/chains").json()["today"], "2025-01-21")
        response = self.api.post("/api/chains", headers={"X-Lab-Token": ""}, json=self.body)
        self.assertEqual(response.status_code, 403)
        bad = [{"authorized": False}, {"authorized": 1}, {"authorized": "true"}, {"scope": " "},
               {"version": 1}, {"updated": self.clock.return_value}, {"relations": []},
               {"relations": [edge(self.firm, stage(str(i))) for i in range(33)]}]
        for fields in ({"date": "2025-01-22"}, {"date": "2025-02-30"}, {"source": " "},
                       {"mechanism": " "}, {"uncertainty": " "}, {"confidence": "guaranteed"},
                       {"thesis_id": "0" * 64}):
            bad.append({"relations": [dict(self.link, **fields)]})
        for change in bad:
            with self.subTest(change=change):
                response = self.api.post("/api/chains", json={**self.body, **change})
                self.assertIn(response.status_code, (400, 422))
        self.assertEqual(self.store.all("chains"), [])

    def test_rejected_input_is_not_returned_or_stored(self):
        before = self.store.path.read_bytes()
        for change in [{"scope": "密码：private-fixture"}, {"title": "Bearer private-fixture"},
                       {"relations": [dict(self.link, downstream=stage("令牌：private-fixture"))]},
                       {"relations": [dict(self.link, source="https://example.org/?token=private-fixture")]},
                       {"relations": [dict(self.link, mechanism='{"close":12,"volume":22}')]},
                       {"relations": [dict(self.link, uncertainty="日期,收盘价\n2025-01-21,11.50")]}]:
            response = self.api.post("/api/chains", json={**self.body, **change})
            self.assertIn(response.status_code, (400, 422))
            self.assertNotIn("private-fixture", response.text)
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_clock_rollback_hides_future_versions_from_retry_paths_and_chat(self):
        self.link["date"] = "2025-01-18"
        first = self.save()
        session = {"title": "历史讨论", "context": {"kind": "chain", "id": first["id"]}}
        prior = self.api.post("/api/sessions", json=session).json()
        self.clock.return_value = "2025-01-20T15:59:59+00:00"
        self.assertEqual(self.api.get("/api/chains").json()["items"], [])
        self.assertEqual(self.api.post("/api/chains", json=self.body).status_code, 400)
        result = self.api.get("/api/chains/paths", params={"company": "600001", "version_id": first["id"]})
        self.assertEqual(result.status_code, 400)
        self.assertEqual(self.api.post("/api/sessions", json=session).status_code, 400)
        with self.assertRaises(ValueError):
            context.prompt(self.store, prior["context"], "复核")

    def test_write_lock_crossing_shanghai_midnight_cannot_backdate_a_revision(self):
        first = self.save()
        self.clock.side_effect = ["2025-01-21T15:59:59+00:00", "2025-01-21T16:00:00+00:00"]
        revision = dict(self.body, request_id=str(uuid4()), previous_id=first["id"])
        result = self.api.post("/api/chains", json=revision)
        self.clock.side_effect = None
        self.clock.return_value = "2025-01-21T16:00:00+00:00"
        self.assertEqual(result.status_code, 409)
        self.assertEqual(self.api.get("/api/chains").json()["items"], [first])

    def test_original_request_and_concurrent_revisions_are_idempotent(self):
        first = self.save()
        self.assertEqual(self.save(), first)
        self.assertNotIn("request_id", first)
        self.assertNotIn("authorized", first)
        self.assertEqual(self.api.post("/api/chains", json=dict(self.body, scope="覆盖原版")).status_code, 409)
        gate = Barrier(2, timeout=5)

        def revise(scope):
            body = dict(self.body, previous_id=first["id"], request_id=str(uuid4()), scope=scope)
            gate.wait()
            return self.api.post("/api/chains", json=body)

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(revise, ("市场甲", "市场乙")))
        self.assertCountEqual([r.status_code for r in results], [200, 409])
        winner, = [r.json() for r in results if r.is_success]
        self.assertEqual(self.api.get("/api/chains").json()["items"], [winner, first])

    def test_discussion_pins_chain_and_thesis_without_including_thesis_content(self):
        watch = self.api.post("/api/watch", json={"symbol": "600001", "reason": "研究采购成本",
                              "metrics": ["price"], "invalid_if": "合同终止"}).json()
        body = {"request_id": str(uuid4()), "title": "成本假设", "hypothesis": "未授权分享的论点正文",
                "invalid_if": "终止供货", "review_on": "2025-01-30", "authorized": True,
                "origin": {"kind": "watch", "id": watch["id"], "version": watch["rev"]},
                "support": [], "opposition": [], "support_gap": "待查合同", "opposition_gap": "待查替代渠道"}
        thesis = self.api.post("/api/theses", json=body).json()
        chain = self.save(relations=[dict(self.link, thesis_id=thesis["id"])])
        session = self.api.post("/api/sessions", json={"title": "复核影响",
                                "context": {"kind": "chain", "id": chain["id"]}}).json()
        self.assertEqual(session["role"], "chat")
        updated = self.api.post("/api/theses", json=dict(body, request_id=str(uuid4()),
                                previous_id=thesis["id"], hypothesis="新版论点正文")).json()
        self.save(previous_id=chain["id"], request_id=str(uuid4()), scope="新版产业链",
                  relations=[dict(self.link, thesis_id=updated["id"])])
        listing = self.api.get("/api/chains").json()
        for item in listing["theses"]:
            self.assertEqual(set(item), {"id", "title", "version"})
        self.assertEqual({item["id"] for item in listing["theses"]}, {thesis["id"], updated["id"]})
        prompt = context.prompt(self.store, session["context"], "请复核")
        for visible in (chain["scope"], self.link["mechanism"], self.link["source"], thesis["id"]):
            self.assertIn(visible, prompt)
        for hidden in (self.body["request_id"], updated["id"], "新版产业链",
                       thesis["hypothesis"], updated["hypothesis"]):
            self.assertNotIn(hidden, prompt)
        for item in (thesis, updated):
            self.assertNotIn(item["hypothesis"], str(listing))

    def test_modified_evidence_cannot_be_used_in_paths_or_discussion(self):
        chain = self.save()
        row = self.store.get("chains", chain["id"])
        row["relations"][0]["source"] = "篡改后的证据"
        with closing(sqlite3.connect(self.store.path)) as conn, conn:
            conn.execute("UPDATE records SET body=? WHERE kind='chains' AND id=?", (json.dumps(row), chain["id"]))
        session = {"title": "复核", "context": {"kind": "chain", "id": chain["id"]}}
        for response in (self.api.get("/api/chains"), self.api.get("/api/chains/paths?company=600001"),
                         self.api.post("/api/sessions", json=session)):
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("篡改后的证据", response.text)
