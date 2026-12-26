from lab_case import ServiceCase
from paper_fixture import paper_fixture


class PaperAPI(ServiceCase):
    def test_activation_and_replay(self):
        data = {"strategy_id": self.ids[-1], "symbol": "600001.SH"}
        self.assertEqual(self.api.post("/api/paper", json=dict(data, start="2025-01-01")).status_code, 422)
        with paper_fixture():
            created = self.api.post("/api/paper", json=data).json()
            self.assertIsNone(created["as_of"])
            path = "/api/paper/" + created["id"] + "/advance"
            self.assertEqual(self.api.post(path, json={"now":"2030-01-01"}).status_code, 422)
            row = self.api.post(path, json={}).json()
            self.assertEqual(row["equity"], 10379.72)
            self.assertEqual(row["return_pct"], 3.7972)
            self.assertEqual(row["curve"][4]["shares"], 400)
            self.assertEqual(len(row["orders"]), 2)
            self.assertEqual(self.api.post(path, json={}).json(), row)
            self.assertEqual(self.api.get("/api/paper").json(), [row])
            self.assertEqual(self.api.get("/api/records").json()["total"], 0)
            self.assertFalse(self.store.all("charts"))
            self.assertNotIn(b"volume_lots", self.store.path.read_bytes())

    def test_concurrent_updates_have_one_publication(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from equity_agent_lab import market
        from equity_agent_lab.workbench import paper
        from equity_agent_lab.workbench.store import Conflict
        barrier = Barrier(2)
        with paper_fixture():
            row = paper.activate(self.store, self.ids[-1], "600001.SH")
            snapshot = market.get_history.return_value

            def fetch(*args, **kwargs):
                barrier.wait(timeout=5)
                return snapshot
            market.get_history.side_effect = fetch

            def advance():
                try:
                    return paper.advance(self.store, row["id"])["rev"]
                except Conflict:
                    return -1
            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(sorted(pool.map(lambda _: advance(), range(2))), [-1, 2])
            self.assertEqual(len(self.store.get("paper", row["id"])["orders"]), 2)
