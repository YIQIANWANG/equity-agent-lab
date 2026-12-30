"""Bounded, event-loop-local DSH hosts. A process belongs to exactly one session."""
import asyncio
import hashlib
import json
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from .runtime import _Client, _monitor, _reap


def _signature(args, env, params, overlay):
    # Read only metadata for files outside the project. In particular, never
    # include tokens or the content of a user's profile in the reuse key.
    root = Path(params["cwd"])
    home = Path(env["DSH_HOME"])
    profile = home / "profiles/sdk-preset"
    files = [profile / "cordis.patch.yml", profile / "package.json", home / ".credentials.yaml",
             root / "AGENTS.md", root / "equity_agent_lab/workbench/research_cli.py",
             *sorted((root / "integrations/dsh").glob("*.mjs")),
             *sorted((root / ".agents/skills").glob("*/SKILL.md"))]
    if "equity-gpt-credentials" in overlay:
        files.append(Path.home() / ".dsh/.credentials.yaml")
    stamps = []
    for path in files:
        try:
            stat = path.stat()
            stamps.append((str(path), stat.st_ino, stat.st_mtime_ns, stat.st_size))
        except FileNotFoundError:
            stamps.append((str(path), None))
    return hashlib.sha256(json.dumps([args, env, params, overlay, stamps], sort_keys=True).encode()).digest()


class _Worker:
    def __init__(self, session, signature, root):
        self.session, self.signature = session, signature
        self.sequence = 0
        self.process = self.monitor = self.timer = None
        self.ready = asyncio.Event()
        self.scratch = TemporaryDirectory(dir=root, prefix="dsh-host-")

    async def start(self, args, env, overlay):
        patch = Path(self.scratch.name) / "research.patch.yml"
        patch.write_text(overlay, encoding="utf-8")
        spawn = asyncio.create_task(asyncio.create_subprocess_exec(
            *args, "--patch", str(patch), env=dict(env, TMPDIR=self.scratch.name),
            start_new_session=True, limit=8 * 1024 * 1024,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE))
        try:
            self.process = await asyncio.shield(spawn)
        except asyncio.CancelledError:
            # Acquire the handle even if the caller was cancelled during spawn.
            self.process = await spawn
            raise
        self.monitor = asyncio.create_task(_monitor(self.process.stderr, self.ready, b"EAL_POLICY_READY_V1"))

    def reusable(self, signature):
        return (self.signature == signature and self.process.returncode is None
                and not self.process.stdout.at_eof() and not self.process.stdin.is_closing()
                and not self.monitor.done())

    async def stop(self, graceful=False):
        if self.timer:
            self.timer.cancel()
        proc = self.process
        try:
            if graceful and proc and proc.returncode is None:
                client = _Client(proc, self.session, None, None)
                client.sequence = self.sequence
                with suppress(Exception):
                    await asyncio.wait_for(client.shutdown(), 1)
        finally:
            try:
                if proc:
                    await _reap(proc, self.monitor)
            finally:
                self.scratch.cleanup()


class RuntimePool:
    """Keep idle workers in last-use order, queue excess requests within their timeout."""

    def __init__(self, limit=4, idle_seconds=300):
        if limit < 1 or idle_seconds <= 0:
            raise ValueError("常驻进程数量和空闲期必须为正")
        self.limit, self.idle_seconds = limit, idle_seconds
        self._idle = {}
        self._active = {}
        self._cleanup = set()
        self._gate = None
        self._closed = False

    def _expire(self, worker):
        task = asyncio.create_task(self._evict(worker, worker.timer))
        self._cleanup.add(task)
        task.add_done_callback(self._cleanup.discard)

    async def _evict(self, worker, timer):
        async with self._lock:
            if self._idle.get(worker.session) is worker and worker.timer is timer:
                self._idle.pop(worker.session)
                await worker.stop(graceful=True)

    async def _acquire(self, session, signature, root):
        async with self._lock:
            worker = self._idle.pop(session, None)
            if worker:
                worker.timer.cancel()
                if worker.reusable(signature):
                    return worker
                await worker.stop(graceful=True)
            # One semaphore permit per running turn. The other processes are idle.
            if len(self._idle) + len(self._running) >= self.limit:
                oldest = next(iter(self._idle))
                await self._idle.pop(oldest).stop(graceful=True)
            return _Worker(session, signature, root)

    async def turn(self, session, resume, root, overlay, args, env, params, prompt, emit, approve):
        if self._closed or session in self._active:
            raise RuntimeError("进程池已关闭或会话忙")
        if self._gate is None:
            # FastAPI can construct the application before its event loop exists.
            self._gate = asyncio.Semaphore(self.limit)
            self._lock = asyncio.Lock()
            self._running = set()
        self._active[session] = asyncio.current_task()
        try:
            async with self._gate:
                key = _signature(args, env, params, overlay)
                worker = await self._acquire(session, key, root)
                self._running.add(session)
                try:
                    if worker.process is None:
                        await worker.start(args, env, overlay)
                    client = _Client(worker.process, session, emit, approve)
                    # Keep the JSON-RPC counter. Approval callbacks, billing and
                    # tool responses must always belong to this new turn.
                    client.sequence = worker.sequence
                    if not worker.sequence:
                        await client.initialize(params, resume, worker.ready)
                        # Capture the initialized profile before the first prompt.
                        # Changes during a long turn must invalidate this worker.
                        worker.signature = _signature(args, env, params, overlay)
                    await client.turn(prompt)
                    worker.sequence = client.sequence
                    worker.timer = asyncio.get_running_loop().call_later(self.idle_seconds, self._expire, worker)
                    self._idle[session] = worker
                except BaseException:
                    # Never replay a failed or interrupted prompt. The next user
                    # request may resume the durable session in a clean host.
                    await worker.stop()
                    raise
                finally:
                    self._running.discard(session)
        finally:
            self._active.pop(session, None)

    async def close(self):
        self._closed = True
        tasks = list(self._active.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        workers = list(self._idle.values())
        self._idle.clear()
        await asyncio.gather(*(w.stop(graceful=True) for w in workers), *self._cleanup)
