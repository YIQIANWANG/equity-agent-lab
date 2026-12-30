"""Model selection, metering and probes against an isolated workbench."""
import asyncio
import json
import os
import runpy
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from threading import Event
from unittest.mock import patch

from lab_case import TestClient, create_app

from equity_agent_lab.workbench import models, runtime, stock_research


class Models(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        data = root / "data"
        data.mkdir()
        self.desktop, self.file = data / "desktop-gpt.json", data / "models.json"
        self.desktop.write_text(json.dumps({"id": "gpt-fixture", "contextWindow": 4096, "maxTokens": 500}))
        self.file.write_text(json.dumps([{"provider": "fixture", "model": "lab/stock",
                                             "input_rate": 1, "output_rate": 2}]))
        self.calls = []
        stack.enter_context(patch.object(runtime, "run", self.respond))
        self.app = create_app(root)
        self.api = stack.enter_context(TestClient(self.app, base_url="http://127.0.0.1"))
        self.api.headers["X-Lab-Token"] = self.api.get("/api/bootstrap").json()["token"]
        self.store = self.app.state.store
        self.catalog = self.api.get("/api/models").json()
        self.desktop_id, self.stock_id = [m["id"] for m in self.catalog["models"]]

    async def respond(self, prompt, resume, emit, approve, *, gpt=None, route=None, probe=False, agent_id=None, pool=None):
        self.calls.append((resume, gpt, route, probe))
        if probe:
            self.assertFalse(await approve("anything"))
            emit("delta", prompt.split()[-1])
        else:
            emit("session", "private-resume")
            emit("delta", "private-answer")
        if route:
            emit("usage", {"input_tokens": 100, "output_tokens": 50, "cost_usd": None,
                           "uncached_input_tokens": 42, "cache_read_tokens": 58, "cache_write_tokens": 0})

    def post(self, path, expected=200, **body):
        response = self.api.post("/api/" + path, json=body)
        self.assertEqual(response.status_code, expected, response.text)
        return response.json()

    def send(self, key, request="first", expected=200):
        path = "sessions/" + key
        self.post(path + "/turns", expected, request_id=request, message="private-question")
        if expected == 200:
            return json.loads(self.api.get("/api/" + path + "/events").text.splitlines()[-1])

    def test_agent_defaults_validate_all_bindings_and_allow_reset(self):
        defaults = self.catalog["defaults"]
        self.assertEqual(set(defaults), {row["id"] for row in self.api.get("/api/agents").json()["items"]})
        self.assertEqual(defaults["investment-assistant"], self.desktop_id)
        self.assertEqual(sum(model is None for model in defaults.values()), 6)
        for bad in ({**defaults, "investment-assistant": None}, {**defaults, "job": self.stock_id},
                    {k: v for k, v in defaults.items() if k != "valuation"}):
            self.post("models/defaults", 400, rev=0, defaults=bad)
        self.post("models/defaults", 409, rev=0, defaults=dict(defaults, valuation="0"*32))
        self.post("models/defaults", rev=0, defaults=dict(defaults, valuation=self.stock_id))
        loaded = models.Catalog(self.store)
        self.assertEqual(loaded.model_for("valuation"), self.stock_id)
        self.assertEqual(loaded.model_for("risk-review"), self.desktop_id)
        self.post("models/defaults", rev=1, defaults=defaults)
        self.assertEqual(models.Catalog(self.store).model_for("valuation"), self.desktop_id)
        self.assertFalse(self.calls)

    def test_legacy_defaults_migrate_without_writes_or_changes_to_bound_jobs(self):
        old = {"chat": self.desktop_id, "stock": self.stock_id, "strategy": self.desktop_id, "job": "a"*32}
        saved = self.store.put("settings", "models", {"defaults": old})
        job = self.store.put("jobs", "existing", {"model_id": old["job"]})
        loaded = models.Catalog(self.store)
        self.assertEqual(self.store.get("settings", "models"), saved)
        expected = {**self.catalog["defaults"], "equity-research": self.stock_id}
        self.assertEqual(loaded.defaults, expected)
        loaded.save(loaded.rev, loaded.routes, loaded.defaults)
        self.assertEqual(self.store.get("settings", "models")["defaults"], expected)
        self.assertEqual(self.store.get("jobs", "existing"), job)
        self.assertFalse(self.calls)

    def test_active_conversation_blocks_removal_of_its_specialist_model(self):
        self.post("models/add", rev=0, model="gpt-extra", contextWindow=4096, maxTokens=300)
        added = next(r.id for r in self.app.state.chat.catalog.routes.values() if r.source == "user")
        defaults = self.catalog["defaults"]
        self.post("models/defaults", rev=1, defaults=dict(defaults, valuation=added))
        self.post("models/remove", 409, rev=2, id=added)
        self.store.put("sessions", "active", {"title": "会话", "model_id": self.desktop_id,
                                              "auto_dispatch": True, "agent_models": {"valuation": added}})
        self.api.get("/api/sessions/active/events").raise_for_status()
        stream = self.app.state.chat.streams["active"]
        stream.active = "turn"
        self.post("models/defaults", rev=2, defaults=defaults)
        self.post("models/remove", 409, rev=3, id=added)
        stream.active = None
        self.post("models/remove", rev=3, id=added)

    def test_failed_import_keeps_same_model_reserved_for_parallel_stock_snapshot_and_commentary(self):
        self.post("models/add", rev=0, model="gpt-extra", contextWindow=4096, maxTokens=300)
        catalog = self.app.state.chat.catalog
        added = next(r.id for r in catalog.routes.values() if r.source == "user")
        defaults = self.catalog["defaults"]
        self.post("models/defaults", rev=1, defaults={**defaults, "investment-assistant": added})
        snapshot, comment, organize = Event(), Event(), Event()
        release = Event()
        wait_comment = self.api.portal.call(asyncio.Event)
        wait_import = self.api.portal.call(asyncio.Event)

        def fetch(*args):
            snapshot.set()
            self.assertTrue(release.wait(5))
            return {"as_of": "2025-01-17", "source": "synthetic", "warnings": [],
                    "values": [{"label": "MA20", "value": "3 元"}]}

        async def respond(prompt, resume, emit, approve, **kwargs):
            if "个股简评。" in prompt:
                comment.set()
                await asyncio.wait_for(wait_comment.wait(), 5)
                emit("delta", "仍需复核。")
            else:
                organize.set()
                await asyncio.wait_for(wait_import.wait(), 5)
                raise ValueError("模拟失败")

        body = {"model_id": added, "model_rev": 2, "authorized": True, "request_id": "test"}
        with patch("equity_agent_lab.workbench.watch.snapshot", fetch), \
                patch.object(runtime, "run", respond), ThreadPoolExecutor(2) as pool:
            stock = pool.submit(self.api.post, "/api/analysis", json=dict(body, symbol="600001", kind="technical"))
            source = pool.submit(self.api.post, "/api/sources/organize",
                                 json=dict(body, title="研究", text="原文", source="测试"))
            try:
                self.assertTrue(snapshot.wait(2) and organize.wait(2))
                self.post("models/defaults", rev=2, defaults=defaults)
                self.api.portal.call(wait_import.set)
                self.assertEqual(source.result(timeout=3).status_code, 400)
                self.post("models/remove", 409, rev=3, id=added)
                release.set()
                self.assertTrue(comment.wait(2))
                self.post("models/remove", 409, rev=3, id=added)
            finally:
                release.set()
                self.api.portal.call(wait_import.set)
                self.api.portal.call(wait_comment.set)
            stock.result().raise_for_status()
        self.post("models/remove", rev=3, id=added)

    def test_assistant_default_pins_resume_and_charges_each_request_once(self):
        defaults = self.catalog["defaults"]
        self.post("models/defaults", rev=0, defaults={**defaults, "investment-assistant": self.stock_id})
        old = self.post("sessions", title="研究", role="stock")["id"]
        first = self.send(old)["usage"]
        self.assertEqual((first["role"], first["cost_usd"], first["estimated"]), ("stock", .0002, True))
        self.assertGreaterEqual(first["duration_ms"], 0)
        self.assertEqual((first["uncached_input_tokens"],first["cache_read_tokens"],first["cache_write_tokens"]),
                         (42,58,0))
        self.assertLessEqual(0,first["first_text_ms"])
        self.assertLessEqual(first["first_text_ms"],first["duration_ms"])
        self.send(old)
        self.post("models/defaults", rev=1, defaults=defaults)
        self.send(old, "second")
        self.assertEqual([call[2][:2] for call in self.calls], [("fixture", "lab/stock")] * 2)
        self.assertEqual([call[0] for call in self.calls], [None, "private-resume"])
        new = self.post("sessions", title="新会话", role="stock")["id"]
        usage = self.send(new)["usage"]
        self.assertEqual(self.calls[-1], (None, {"id": "gpt-fixture", "contextWindow": 4096, "maxTokens": 500},
                                          None, False))
        self.assertIsNone(usage["input_tokens"])
        self.assertIsNone(usage["cost_usd"])
        history = self.api.get("/api/usage")
        self.assertEqual(len(history.json()["items"]), 3)
        self.assertNotIn("private-", history.text + str(self.store.all("usage")))

    def test_pre_m35_history_recovers_only_unique_split_without_rewriting(self):
        saved = self.store.put("usage", "old", {"input_tokens": 1000, "output_tokens": 20,
                               "uncached_input_tokens": 12, "cache_write_tokens": 91, "cache_read_tokens": None})
        row, = self.api.get("/api/usage").json()["items"]
        self.assertEqual((row["cache_read_tokens"], row["cache_hit_pct"], row["non_hit_input_tokens"]),
                         (897, 89.7, 103))
        self.assertTrue(row["cache_read_inferred"])
        self.assertFalse(row["cache_write_inferred"])
        self.assertEqual(row["attempts"], [])
        self.assertEqual(saved, self.store.get("usage", "old"))

    def test_ambiguous_missing_or_invalid_history_does_not_imply_a_cache_hit(self):
        for i, fields in enumerate([{}, {"uncached_input_tokens": 30},
                                    {"cache_read_tokens": 110}, {"cache_read_tokens": 50, "cache_write_tokens": 80},
                                    {"uncached_input_tokens": 30, "cache_write_tokens": False},
                                    {"uncached_input_tokens": 30, "cache_write_tokens": 90}]):
            self.store.put("usage", str(i), dict(input_tokens=100, output_tokens=1, **fields))
        for item in self.api.get("/api/usage").json()["items"]:
            self.assertIsNone(item["cache_hit_pct"])
            self.assertIsNone(item["cache_read_tokens"])
            self.assertFalse(item["cache_read_inferred"])

    def test_attempts_have_a_closed_numeric_projection_in_storage_events_and_history(self):
        async def runner(prompt, resume, emit, approve, **kwargs):
            emit("delta", "private-answer")
            attempt = {"step": 1, "retry": 0, "status": "done", "input_tokens": 90, "output_tokens": 2,
                       "uncached_input_tokens": 5, "cache_write_tokens": 10,
                       "secret": "private-message", "cache_hit_pct": "private-raw"}
            emit("usage", dict(attempt, attempts=[attempt]))

        with patch.object(runtime, "run", runner):
            item = self.send(self.post("sessions", title="测试")["id"])["usage"]
        self.assertEqual(item["cache_hit_pct"], 83.33)
        self.assertEqual(item["attempts"][0]["cache_read_tokens"], 75)
        self.assertTrue(item["attempts"][0]["cache_read_inferred"])
        self.assertEqual(self.api.get("/api/usage").json()["items"], [item])
        self.assertNotIn("private-", repr(self.store.all("usage")) + str(item))

    def test_model_permissions_revision_and_removed_or_legacy_sessions(self):
        body = {"rev": 0, "model": "gpt-extra", "contextWindow": 4096, "maxTokens": 300}
        for extra in [{"apiKey": "private-value"}, {"url": "private-host"}, {"input_rate": 1},
                      {"maxTokens": 5000}, {"model": "../other"}]:
            self.assertNotIn("private-", str(self.post("models/add", 422, **{**body, **extra})))
        self.post("models/add", **body)
        self.post("models/add", 409, **dict(body, model="gpt-stale"))
        loaded = models.Catalog(self.store)
        added = next(m for m in loaded.routes.values() if m.source == "user")
        self.assertEqual(loaded.rev, 1)
        old = self.post("sessions", title="会话", model_id=added.id)["id"]
        self.post("models/remove", 400, rev=1, id=self.desktop_id)
        self.post("models/remove", rev=1, id=added.id)
        self.send(old, expected=409)
        self.store.put("sessions", "legacy", {"title": "M14", "resume": "private-history"})
        self.send("legacy", expected=409)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store.all("turns"), [])

    def test_material_preview_keeps_source_when_default_model_disappears(self):
        watch = self.post("watch", symbol="600001.SH", reason="新增产能", metrics=["price"], invalid_if="延期")
        source = {"kind": "watch", "id": watch["id"], "rev": watch["rev"]}
        body = {"title": "讨论", "context": source, "auto_dispatch": True}
        self.post("models/defaults", rev=0, defaults={**self.catalog["defaults"], "investment-assistant": self.stock_id})
        self.assertEqual(self.post("sessions/preview", **body)["model_id"], self.stock_id)
        old = self.post("sessions", **body)
        self.file.unlink()
        self.app.state.chat.catalog = models.Catalog(self.store)

        preview = self.post("sessions/preview", **body)
        self.assertIsNone(preview["model_id"])
        self.assertEqual(preview["role"], "stock")
        self.assertEqual(preview["context"], old["context"])
        self.post("sessions/preview", 409, **body, model_id=self.stock_id)
        self.post("sessions", 409, **body)
        self.send(old["id"], expected=409)
        self.assertEqual(len(self.store.all("sessions")), 1)
        self.assertFalse(self.calls)
        chosen = self.post("sessions", **body, model_id=self.desktop_id)
        self.assertEqual(chosen["model_id"], self.desktop_id)
        self.assertEqual(chosen["context"], old["context"])
        self.assertEqual(self.app.state.chat.catalog.model_for(), self.stock_id)

    def test_fixed_agent_backtest_error_points_to_strategy_shortcut(self):
        legacy = self.post("sessions", title="财报", agent_id="financial-analysis")
        error = self.post("sessions/" + legacy["id"] + "/turns", 400, request_id="one", message="回测已有策略")
        self.assertIn("策略分析", error["detail"])
        self.assertNotIn("模型", error["detail"])
        self.assertFalse(self.calls)

    def test_promoted_user_model_preserves_prices_and_uses_new_limits(self):
        self.post("models/add", rev=0, model="gpt-extra", contextWindow=4096, maxTokens=500,
                  input_rate=3, output_rate=4)
        self.desktop.write_text(json.dumps({"id": "gpt-extra", "contextWindow": 8000, "maxTokens": 800}))
        catalog = models.Catalog(self.store)
        promoted = next(r for r in catalog.routes.values() if r.source == "builtin")
        self.assertEqual((promoted.spec.maxTokens, promoted.spec.output_rate), (800, 4))
        self.assertNotIn(catalog.defaults["investment-assistant"], catalog.routes)

    def test_sensitive_or_ambiguous_configuration_fails_closed(self):
        for row in ({"model": "sk-forbidden"}, {"model": "lab", "token": "private-value"},
                    {"model": "lab", "url": "private-url"}, {"model": "lab", "output_rate": 1}):
            self.file.write_text(json.dumps([dict(provider="fixture", **row)]))
            with self.assertRaisesRegex(ValueError, "^本机模型清单无效，请核对字段、重复项和费率$"):
                models.Catalog(self.store)
        with patch.dict(os.environ, {"EAL_DSH_ENABLED": "0"}, clear=True):
            closed = models.Catalog(self.store, local=True)
            self.assertTrue(closed.disabled)
            self.assertEqual(closed.routes, {})
        self.file.unlink()
        self.file.symlink_to(self.desktop)
        with self.assertRaisesRegex(ValueError, "模型清单无效"):
            models.Catalog(self.store)

    def test_no_silent_file_default_and_private_home_only_in_backend(self):
        self.desktop.unlink()
        self.assertEqual(set(models.Catalog(self.store).defaults.values()), {None})
        home = str(self.file.parent / "private-home")
        Path(home).mkdir()
        with patch.dict(os.environ, {"EAL_DSH_ENABLED": "1", "EAL_DSH_HOME": home,
                                        "EAL_DSH_PROVIDER": "fixture", "EAL_DSH_MODEL": "lab/stock"}, clear=True):
            catalog = models.Catalog(self.store, local=True)
        self.assertEqual(len(catalog.routes), 1)
        self.assertNotIn(home, str(catalog.public()))
        self.assertEqual(catalog.resolve(catalog.model_for("strategy-research")).spec.input_rate, 1)

    def test_health_and_probes_are_explicit_and_redacted(self):
        with patch.object(stock_research, "_quote", return_value={"status": "partial"}) as quote:
            state = self.api.get("/api/health").json()
            self.assertTrue(state["backend"] and state["scheduler"])
            self.assertIsNone(state["market"])
            self.assertFalse(state["models"] or self.calls or quote.called)
            self.post("health/market", 422, symbol="other")
            self.assertTrue(self.post("health/market")["partial"])
            quote.assert_called_once_with("600519.SH")
        with patch.object(stock_research, "_quote", side_effect=ValueError("private-host")):
            self.assertFalse(self.post("health/market")["ok"])
        self.post("models/test", 422, id=self.stock_id, prompt="untrusted")
        self.assertTrue(self.post("models/test", id=self.stock_id)["ok"])
        self.assertEqual((self.calls[0][0], self.calls[0][3]), (None, True))
        self.assertEqual(self.store.all("sessions"), [])
        with patch.object(runtime, "run", side_effect=ValueError("private-provider-error")):
            self.assertFalse(self.post("models/test", id=self.desktop_id)["ok"])
        self.assertNotIn("private-", self.api.get("/api/health").text)
        self.assertEqual([(r["role"], r["status"]) for r in self.store.all("usage")],
                         [("test", "error"), ("test", "done")])

    def test_cancelled_turn_releases_route_and_records_unknown_usage(self):
        async def slow(*args, **kwargs):
            await asyncio.Event().wait()

        with patch.object(runtime, "run", slow):
            path = "sessions/" + self.post("sessions", title="中止")["id"]
            self.post(path + "/turns", request_id="request", message="暂停")
            self.post(path + "/cancel", turn="request")
            self.api.get("/api/" + path + "/events")
        row, = self.store.all("usage")
        self.assertEqual((row["status"], row["cost_usd"]), ("cancelled", None))
        self.assertFalse(self.api.get("/api/health").json()["models"])

    def test_streams_cannot_block_application_shutdown_indefinitely(self):
        with patch("equity_agent_lab.workbench.app.create_app", return_value=self.app), patch("uvicorn.run") as run:
            runpy.run_module("equity_agent_lab.workbench.__main__", run_name="__main__")
        self.assertEqual(run.call_args.kwargs["timeout_graceful_shutdown"], 2)
