"""Offline isolation, metering and non-replay guarantees for document generation."""
import asyncio
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from optional_deps import workbench_imports

with workbench_imports():
    from equity_agent_lab.workbench import models, writing
    from equity_agent_lab.workbench.chat import Chat
    from equity_agent_lab.workbench.store import Conflict, Store


class WritingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        catalog = models.Catalog(self.store)
        for role in ("stock", "chat"):
            catalog._register(models.FileModel(provider="synthetic", model=role), "file")
        routes = {r.model: r.id for r in catalog.routes.values()}
        catalog.defaults.update({"investment-assistant": routes["chat"], "equity-research": routes["stock"]})
        self.chat = Chat(self.store, None, catalog)

    async def call(self, **changes):
        args = {"role": "stock", "key": "private-key", "prompt": "private-input", "authorized": True}
        return await writing.generate(self.chat, **dict(args, **changes))

    async def test_isolated_runner_and_usage_omit_material(self):
        async def run(message, resume, emit, approve):
            self.assertIsNone(resume)
            self.assertEqual(message, "投研评审：private-input")
            self.assertFalse(await approve("shell"))
            emit("session", "private-session")
            emit("usage", {"input_tokens": 17, "output_tokens": 2, "data": "private-data"})
            emit("delta", " private-")
            emit("delta", "output ")

        route = self.chat.catalog.resolve(self.chat.catalog.defaults["equity-research"])
        with patch.object(route, "runner", return_value=run) as runner:
            self.assertEqual(await self.call(), "private-output")
            runner.assert_called_once_with(review=True)
        row, = self.store.all("usage")
        self.assertEqual((row["model"], row["role"], row["status"], row["input_tokens"]),
                         ("stock", "stock", "done", 17))
        self.assertNotIn("private-", str(self.store.snapshot("usage", "turns")))
        self.assertEqual(self.store.all("sessions"), [])

    async def test_authorization_and_reservation_precede_calls(self):
        self.chat.run = AsyncMock()
        for bad in ({"authorized": False}, {"authorized": 1}, {"key": ""},
                    {"prompt": " "}, {"role": "job"}, {"model_id": "unknown"}):
            with self.assertRaises(ValueError):
                await self.call(**bad)
        with patch.object(self.store, "put", side_effect=sqlite3.OperationalError), \
                self.assertRaisesRegex(ValueError, "未调用"):
            await self.call()
        self.chat.run.assert_not_called()
        self.assertEqual(self.store.all("turns"), [])

    async def test_parallel_duplicate_and_changed_model_replay(self):
        async def run(message, resume, emit, approve):
            emit("delta", "ok")

        self.chat.run = AsyncMock(side_effect=run)
        override = self.chat.catalog.defaults["investment-assistant"]
        replies = await asyncio.gather(self.call(model_id=override), self.call(), return_exceptions=True)
        self.assertEqual(replies[0], "ok")
        self.assertIsInstance(replies[1], Conflict)
        with self.assertRaises(Conflict):
            await self.call(prompt="new prompt")
        self.chat.run.assert_awaited_once()
        self.assertEqual(self.store.all("usage")[0]["model"], "chat")

    async def test_timeout_error_tool_empty_and_oversized_output(self):
        async def run(message, resume, emit, approve):
            emit("usage", {"input_tokens": 4})
            if scenario == "timeout":
                await asyncio.sleep(1)
            if scenario == "exception":
                raise RuntimeError("private-error")
            if scenario == "tool":
                emit("tool", "shell")
            emit("delta", "x" * (writing._LIMIT + 1) if scenario == "size" else "")

        for scenario in ("timeout", "exception", "tool", "empty", "size"):
            self.chat.run = AsyncMock(side_effect=run)
            with patch.object(writing, "_TIMEOUT", .05), self.assertRaises(ValueError) as exc:
                await self.call(key=scenario)
            self.assertNotIn("private-", str(exc.exception))
            if scenario == "timeout":
                self.assertIn("超时", str(exc.exception))
            with self.assertRaises(Conflict):
                await self.call(key=scenario)
            self.chat.run.assert_awaited_once()
        self.assertEqual([(r["status"], r["input_tokens"]) for r in self.store.all("usage")],
                         [("error", 4)] * 5)

    async def test_provider_failure_keeps_details_private_and_reserves_request(self):
        class ProviderFailure(Exception):
            pass

        marker = "private-provider-marker"
        self.chat.run = AsyncMock(side_effect=ProviderFailure(marker))
        with self.assertNoLogs(level="WARNING"), self.assertRaises(ValueError) as exc:
            await self.call()
        self.assertIn("模型调用失败", str(exc.exception))
        self.assertNotIn(marker, str(exc.exception))
        self.assertNotIn(marker, str(self.store.snapshot("usage", "turns")))
        self.assertEqual(self.store.all("usage")[0]["status"], "error")
        with self.assertRaises(Conflict):
            await self.call()
        self.chat.run.assert_awaited_once()

    async def test_cancelled_call_cannot_be_reissued(self):
        self.chat.run = AsyncMock(side_effect=asyncio.CancelledError)
        with self.assertRaises(asyncio.CancelledError):
            await self.call()
        self.assertEqual(self.store.all("usage")[0]["status"], "cancelled")
        with self.assertRaises(Conflict):
            await self.call()
        self.chat.run.assert_awaited_once()
