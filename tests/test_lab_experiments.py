"""Local experiment authorization, lock consistency, replay and chat scope."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from lab_case import ServiceCase
from equity_agent_lab import market
from equity_agent_lab.providers import read_json
from equity_agent_lab.research import lab
from equity_agent_lab.workbench import context
from equity_agent_lab.workbench.store import Store


LAB = "/api/lab"
PREVIEW = LAB + "/preflight"
LOCK = LAB + "/lock"
SAMPLES = Path(__file__).resolve().parents[1] / "examples"


class LockedExperiments(ServiceCase):
    def setUp(self):
        super().setUp()
        self.body = dict(source="sample", strategies=self.ids, train_end="2025-01-17",
                         end="2025-01-24", benchmark="000300.SH", extra_bps=10)
        network = patch.object(market.common, "urlopen", side_effect=AssertionError("offline"))
        network.start()
        self.addCleanup(network.stop)

    def post(self, url, body):
        response = self.api.post(url, json=body)
        response.raise_for_status()
        return response.json()

    def confirmation(self):
        preview = self.post(PREVIEW, self.body)
        return dict(self.body, preflight_id=preview["id"], authorized=True)

    def test_preview_is_read_only_and_rejects_ambiguous_or_untrusted_options(self):
        before = self.store.path.read_bytes()
        for change in [dict(strategies=[]), dict(strategies=self.ids[:1] * 2),
                       dict(strategies=["a" * 64]), dict(source="online"), dict(plan={}),
                       dict(train_end="2025-01-18"), dict(strategies=self.ids * 7),
                       dict(extra_bps=True), dict(extra_bps=0), dict(extra_bps=501), dict(extra_bps=2.5),
                       dict(frequency="minute"), dict(benchmark="000905.SH"), dict(authorized=True),
                       dict(plan={"secret": "private-fixture"}, source="online")]:
            with self.subTest(change=change):
                result = self.api.post(PREVIEW, json=dict(self.body, **change))
                self.assertIn(result.status_code, (400, 422))
                self.assertNotIn("private-fixture", result.text)
        first = self.post(PREVIEW, self.body)
        self.assertEqual(self.post(PREVIEW, dict(self.body, strategies=self.ids[::-1])), first)
        self.assertEqual(self.api.get(LAB).json(), [])
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertFalse((self.root / "results").exists())

    def test_authentication_and_explicit_confirmation_at_both_write_steps(self):
        confirmation = self.confirmation()
        path = LAB + "/" + confirmation["preflight_id"]
        for url, body in [(PREVIEW, self.body), (LOCK, confirmation), (path + "/run", {"authorized": True})]:
            self.assertEqual(self.api.post(url, json=body, headers={"X-Lab-Token": ""}).status_code, 403)
        for url, body in [(LOCK, confirmation), (path + "/run", {"authorized": True})]:
            for authorized in (False, "true", 1, None):
                with self.subTest(url=url, authorized=authorized):
                    rejected = self.api.post(url, json=dict(body, authorized=authorized))
                    self.assertIn(rejected.status_code, (400, 422))
            if url == LOCK:
                self.assertEqual(self.api.get(LAB).json(), [])
                self.post(LOCK, body)
        for url in (LAB, path):
            self.assertEqual(self.api.get(url, headers={"X-Lab-Token": ""}).status_code, 403)
        for attempt in (dict(extra_bps=5), dict(strategies=self.ids[:1]), dict(end="2025-01-23")):
            result = self.api.post(path + "/run", json=dict(attempt, authorized=True))
            self.assertEqual(result.status_code, 422)
        self.assertIsNone(self.api.get(path).json()["result"])

    def test_preview_drift_stops_lock_or_execution_and_retains_original_settings(self):
        confirmation = self.confirmation()
        for changed in [dict(extra_bps=20), dict(end="2025-01-23"), dict(train_end="2025-01-16"),
                        dict(strategies=self.ids[:1]), dict(preflight_id="a" * 64)]:
            self.assertEqual(self.api.post(LOCK, json=dict(confirmation, **changed)).status_code, 409)
        revised = read_json(SAMPLES / "research.json")
        revised["benchmark"]["data"][0]["close"] = 101
        with patch("equity_agent_lab.workbench.lab._data", return_value=revised):
            self.assertEqual(self.api.post(LOCK, json=confirmation).status_code, 409)
        self.assertEqual(self.api.get(LAB).json(), [])
        locked = self.post(LOCK, confirmation)
        path = LAB + "/" + locked["id"]
        with patch("equity_agent_lab.workbench.lab._data", return_value=revised):
            response = self.api.post(path + "/run", json={"authorized": True})
            self.assertEqual(response.status_code, 409)
        self.assertEqual(self.api.get(path).json(), locked)
        self.assertIsNotNone(self.post(path + "/run", {"authorized": True})["result"])

    def test_concurrent_runs_compute_once_and_finished_requests_do_not_access_data(self):
        confirmation = self.confirmation()
        locked = self.post(LOCK, confirmation)
        self.assertEqual(self.post(LOCK, confirmation), locked)
        self.assertFalse(self.api.get(LAB).json()[0]["completed"])
        path = LAB + "/" + locked["id"]
        gate = Barrier(4, timeout=10)

        def submit():
            gate.wait()
            return self.post(path + "/run", {"authorized": True})

        with patch.object(lab, "run", wraps=lab.run) as simulation, ThreadPoolExecutor(4) as workers:
            requests = [workers.submit(submit) for _ in range(4)]
            replies = [future.result() for future in requests]
            self.assertEqual(simulation.call_count, 1)
        completed = replies[0]
        self.assertTrue(all(row == completed for row in replies))
        self.assertEqual(dict(completed, result=None), locked)
        self.assertEqual(completed["result"]["winner"]["name"], "three-down")
        with patch("equity_agent_lab.workbench.lab._data", side_effect=AssertionError("refetched")):
            self.assertEqual(self.post(path + "/run", {"authorized": True}), completed)
            self.assertEqual(self.api.get(path).json(), completed)
        summary, = self.api.get(LAB).json()
        self.assertTrue(summary["completed"])
        self.assertEqual(summary["id"], locked["id"])
        self.assertNotIn("result", summary)

    def test_only_completed_experiments_can_be_discussed_and_no_raw_series_are_retained(self):
        locked = self.post(LOCK, self.confirmation())
        key = locked["id"]
        ref = dict(title="实验复核", context=dict(kind="lab", id=key))
        self.assertIn(self.api.post("/api/sessions", json=ref).status_code, (400, 409))
        completed = self.post(f"{LAB}/{key}/run", {"authorized": True})
        session = self.post("/api/sessions", ref)
        self.assertEqual(session["role"], "strategy")
        prompt = context.prompt(Store(self.root), session["context"], "比较成本")
        self.assertIn(completed["result"]["run_sha256"], prompt)
        self.assertIn("three-down", prompt)
        for field in ('"members"', '"strategies"', '"filters"'):
            self.assertNotIn(field, prompt)
        saved = json.dumps(self.store.get("lab", key))
        for field in ('"histories"', '"volume_lots"', '"financials"', '"close"', '"open"', '"equity_curve"'):
            self.assertNotIn(field, saved)
            self.assertNotIn(field, prompt)

    def test_altered_result_is_never_replayed_or_sent_to_chat(self):
        key = self.post(LOCK, self.confirmation())["id"]
        path = LAB + "/" + key
        self.post(path + "/run", {"authorized": True})
        record = self.store.get("lab", key)
        record["result"]["scenarios"][0]["return_pct"] = 999
        # Leave the revision and timestamps intact to exercise the content check.
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("UPDATE records SET body=? WHERE kind='lab' AND id=?", (json.dumps(record), key))
        for response in [self.api.get(path), self.api.post(path + "/run", json={"authorized": True}),
                         self.api.post("/api/sessions", json=dict(title="复核", context=dict(kind="lab", id=key)))]:
            self.assertIn(response.status_code, (400, 409))
        self.assertEqual(self.store.all("sessions"), [])
