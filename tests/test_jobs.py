import asyncio
import sqlite3
import time
from datetime import date, datetime
from unittest.mock import patch

from job_fixture import sample_screen
from lab_case import ServiceCase
from validation_fixture import portfolio

from equity_agent_lab.market import SHANGHAI
from equity_agent_lab.workbench import jobs


def clock(hour, day=9):
    return datetime(2025, 1, day, hour, tzinfo=SHANGHAI)


class Jobs(ServiceCase):
    def setUp(self):
        super().setUp()
        self.plan = portfolio()["plan"]
        self.body = {"name": "收盘实验", "at": "16:00", "plan": self.plan, "window_days": 30, "analyze": False}
        self.scheduler = self.app.state.scheduler

    def create(self, **changes):
        response = self.api.post("/api/jobs", json={**self.body, **changes})
        response.raise_for_status()
        return response.json()

    def tick(self, when):
        self.api.portal.call(self.scheduler.tick, when)

    def finish(self):
        for _ in range(200):
            rows = self.api.get("/api/jobs/runs").json()
            if rows and all(r["status"] != "running" for r in rows):
                return rows[0]
            time.sleep(.01)
        self.fail("执行超时")

    def test_scheduled_offline_and_dedup(self):
        with patch.object(jobs, "clock", return_value=clock(14)), \
             patch.object(jobs.screening, "compute", side_effect=sample_screen) as screen:
            job = self.create()
            self.assertFalse(job["enabled"])
            self.tick(clock(17))
            self.assertEqual(self.store.all("runs"), [])
            url = "/api/jobs/" + job["id"] + "/toggle"
            self.api.post(url, json={"rev":1, "enabled":True}).raise_for_status()
            self.tick(clock(15))
            self.assertEqual(self.store.all("runs"), [])
            self.tick(clock(16))
            self.tick(clock(17))
            self.assertEqual(self.finish()["status"], "succeeded")
            self.tick(clock(18))
            screen.assert_called_once()
            self.assertEqual(self.api.post(url, json={"rev":1, "enabled":False}).status_code, 409)
            self.api.post(url, json={"rev":2, "enabled":False}).raise_for_status()
            self.tick(clock(16,10))
            self.assertEqual(len(self.store.all("runs")), 1)

    def test_locked_job_terminal_write_retries_only_the_status(self):
        put = self.store.put
        blocked = []

        def write(kind, key, body, rev=0):
            if kind == "runs" and body.get("status") == "succeeded":
                blocked.append(key)
                raise sqlite3.OperationalError("database is locked")
            return put(kind, key, body, rev)

        async def settle():
            await asyncio.gather(*self.scheduler.active)

        with patch.object(jobs, "clock", return_value=clock(14)), \
             patch.object(jobs.screening, "compute", side_effect=sample_screen) as screen:
            job = self.create()
            self.api.post("/api/jobs/" + job["id"] + "/toggle",
                          json={"rev": job["rev"], "enabled": True}).raise_for_status()
            with patch.object(self.store, "put", side_effect=write):
                self.tick(clock(16))
                self.api.portal.call(settle)
            run, = self.store.all("runs")
            self.assertEqual(blocked, [run["id"]])
            self.assertEqual(run["status"], "running")
            self.tick(clock(17))
            done = self.finish()
            self.assertEqual((done["status"], done["result_id"]), ("succeeded", run["result_id"]))
            screen.assert_called_once()

    def test_no_browser_and_restart_recovery(self):
        with patch.object(jobs, "clock", return_value=clock(14)):
            job = self.create()
            self.api.post("/api/jobs/"+job["id"]+"/toggle", json={"enabled": True, "rev": 1}).raise_for_status()
        async def background():
            await self.scheduler.close()
            with patch.object(jobs, "clock", return_value=clock(17)), \
                 patch.object(jobs.screening, "compute", return_value=None) as screen:
                self.scheduler.start()
                for _ in range(100):
                    await asyncio.sleep(.01)
                    rows = self.store.all("runs")
                    if rows and rows[0]["status"] == "skipped":
                        break
                self.assertEqual(rows[0]["status"], "skipped")
                await self.scheduler.close()
                self.store.put("runs","aborted",{"status": "running","attempt": 1,"failures": []})
                self.scheduler.start()
                await asyncio.sleep(.04)
                screen.assert_called_once()
                self.assertEqual(self.store.get("runs","aborted")["status"], "failed")
        self.api.portal.call(background)

    def test_analysis_failure_retry_keeps_original_screen(self):
        outputs = []

        async def agent(prompt, resume, emit, approve):
            outputs.append(prompt)
            if len(outputs) == 1:
                raise ValueError("token=must-not-log")
            emit("delta", "已复核")
        self.app.state.chat.run = agent
        job = self.create(analyze=True)
        with patch.object(jobs.runner, "latest_close", return_value=date(2025,1,9)), \
             patch.object(jobs.screening, "compute", side_effect=sample_screen) as screen:
            path = "/api/jobs/" + job["id"] + "/run"
            for _ in range(2):
                self.api.post(path,json={"request_id": "same", "rev": job["rev"]}).raise_for_status()
            row = self.finish()
            self.assertEqual(row["status"],"failed")
            self.assertNotIn("must-not-log",str(row))
            self.assertIn("DSH",row["error"])
            retry = "/api/jobs/runs/" + row["id"] + "/retry"
            self.api.post(retry, json={"rev": row["rev"]}).raise_for_status()
            self.assertEqual(self.api.post(retry,json={"rev": row["rev"]}).status_code,409)
            result = self.finish()
            self.assertEqual(result["status"],"succeeded")
            self.assertEqual(result["attempt"],2)
            self.assertEqual(len(result["failures"]),1)
            path = "/api/records/" + result["result_id"]
            view = self.api.get(path + "?view=true").json()
            self.assertFalse(view["synthetic"])
            self.assertEqual(view["record"], self.api.get(path).json())
            self.assertIn(result["result_id"],outputs[-1])
            self.assertEqual(result["session_id"],row["session_id"])
            screen.assert_called_once()
            session = self.store.get("sessions", result["session_id"])
            self.store.put("sessions", session["id"], dict(session, deleted=True), session["rev"])
            self.assertIsNone(self.api.get("/api/jobs/runs").json()[0]["session_id"])

    def test_no_paths_or_implicit_enable(self):
        for change in ({"at":"14:30"}, {"at":"22:65"}, {"enabled":True},
                       {"path":"/tmp/test.json"}, {"analyze":"yes"}, {"window_days":1}):
            self.assertEqual(self.api.post("/api/jobs",json={**self.body,**change}).status_code,422)
        self.create()
        self.assertEqual(self.api.post("/api/jobs",json=self.body).status_code,409)

    def test_shutdown_discards_inflight_computation(self):
        from threading import Event
        waiting, release, finished = Event(), Event(), Event()

        def held(*args):
            waiting.set()
            release.wait(5)
            try:
                return sample_screen(*args)
            finally:
                finished.set()

        with patch.object(jobs.runner, "latest_close", return_value=date(2025,1,9)), \
             patch.object(jobs.screening, "compute", side_effect=held), \
             patch.object(jobs.screening, "publish", wraps=jobs.screening.publish) as publish:
            job = self.create()
            self.api.post("/api/jobs/"+job["id"]+"/run", json={"request_id": "held", "rev": job["rev"]}).raise_for_status()
            try:
                self.assertTrue(waiting.wait(3))
                self.api.portal.call(self.scheduler.close)
            finally:
                release.set()
            self.assertTrue(finished.wait(3))
            self.assertEqual(self.finish()["status"], "failed")
            publish.assert_not_called()
            self.assertFalse((self.root / "data/results").exists())

    def test_follow_up_uses_only_its_own_terminal_event(self):
        from equity_agent_lab.workbench.chat import Stream
        emit = Stream.emit
        def takeover(stream, kind, text, **extra):
            emit(stream, kind, text, **extra)
            if kind == "done":
                stream.active = "next-user-turn"
                emit(stream, "user", "继续追问")
        async def agent(prompt, resume, emit, approve):
            self.assertIn('"criteria"', prompt)
            emit("delta", "复核完成")
        self.app.state.chat.run = agent
        with patch.object(jobs.runner, "latest_close", return_value=date(2025,1,9)), \
             patch.object(jobs.screening, "compute", side_effect=sample_screen), \
             patch.object(Stream, "emit", takeover):
            job = self.create(analyze=True)
            self.api.post("/api/jobs/"+job["id"]+"/run",json={"request_id": "test", "rev": job["rev"]}).raise_for_status()
            self.assertEqual(self.finish()["status"],"succeeded")
