"""DSH stdio sessions. Interactive chat may opt into a bounded process pool."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import signal
from contextlib import suppress
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..backtest.strategy import strategy_key
from .dsh_home import prepare, project_home
from .external import ProviderFailure, private_result
from .preset import SKILLS

_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}")
# Never infer a safe action from an approval reason, suffix or different server.
ROOT = Path(__file__).resolve().parents[2]
_READ_ONLY = {
    "mcp__equity-lab__records": "查看本地研究记录列表（只读）",
    "mcp__equity-lab__strategies": "查看本地策略版本列表与规则（只读）",
}
_RESEARCH = {
    "mcp__equity-lab__stock_lookup": "核对证券简称和代码",
    "mcp__equity-lab__stock_research": "查询公开数据",
    "mcp__equity-lab__stock_backtest": "验证历史策略",
}
_SECTIONS = {"quote": "行情快照", "history": "日线走势", "financials": "财务摘要",
             "announcements": "公告索引", "news": "新闻线索", "valuation": "静态市盈率",
             "originals": "公告原件", "backtest": "历史回测"}
_STATES = {"ok": "已取得", "partial": "需复核", "unavailable": "未取得"}
_ANNOUNCEMENT = re.compile(
    r"https://(?:static\.cninfo\.com\.cn/finalpage/[0-9]{4}-[0-9]{2}-[0-9]{2}/[0-9]+\.(?i:pdf)"
    r"|www\.cninfo\.com\.cn/new/disclosure/detail\?stockCode=([0-9]{6})&announcementId=[0-9]+"
    r"&orgId=[a-zA-Z0-9]+&announcementTime=[0-9]{4}-[0-9]{2}-[0-9]{2})"
)
_NEWS = re.compile(r"https://(?:finance|stock|data|fund|bank|money|insurance)\.eastmoney\.com/a/[0-9]{12,24}\.html")


def _links(parts, code):
    for key, pattern in (("originals", _ANNOUNCEMENT), ("announcements", _ANNOUNCEMENT), ("news", _NEWS)):
        if key not in parts or parts[key]["status"] == "unavailable":
            continue
        for item in parts[key]["items"][:12]:
            url = item.get("url") if isinstance(item, dict) else None
            if isinstance(url, str) and len(url) <= 320:
                match = pattern.fullmatch(url)
                if match and (key == "news" or match[1] in (None, code[:6])):
                    yield url


def _originals(section, links):
    from .disclosure_research import _title
    items = []
    for row in section.get("items", [])[:8]:
        try:
            day = date.fromisoformat(row["date"]).isoformat()
            state, pages, digest = row["state"], row["pages"], row["sha256"]
            if (not _title(row["title"]) or row["url"] not in links
                    or not _ANNOUNCEMENT.fullmatch(row["url"])
                    or state not in ("verified", "conflict", "index_only")
                    or not isinstance(pages, list) or len(pages) > 100
                    or any(type(p) is not int or not 1 <= p <= 5000 for p in pages)
                    or digest is not None and not re.fullmatch("[0-9a-f]{64}", digest)
                    or state == "verified" and not (pages and digest)):
                continue
            items.append({"date": day, "title": _title(row["title"]), "url": row["url"], "pages": pages,
                          "state": state, "sha256": digest, "correction": row.get("correction") is True})
        except (TypeError, KeyError, ValueError):
            continue
    return items


def _backtest(section, request):
    """Only a successful stock_backtest with consistent call and result can count."""
    if (not request or section["status"] != "ok"
            or section.get("source") not in ("tencent", "eastmoney")):
        return None
    try:
        name, version = section["name"], section["version"]
        if (not re.fullmatch(r"[\w.-]{1,64}", name) or type(version) is not int or version < 1
                or request["strategy_id"] != section["strategy_id"]
                or request["strategy_id"] != strategy_key(name, version)):
            return None
        # Actual trade dates can be inside a requested window with holiday endpoints.
        start, end = date.fromisoformat(request["start"]), date.fromisoformat(request["end"])
        if (section.get("requested_start", section["start"]) != str(start)
                or section.get("requested_end", section["end"]) != str(end)):
            return None
        if start <= date.fromisoformat(section["start"]) < date.fromisoformat(section["end"]) <= end:
            return {"strategy_id": request["strategy_id"], "start": str(start), "end": str(end)}
    except (KeyError, TypeError, ValueError):
        return None


def _tool_json(message):
    return json.loads(next(block["text"] for block in message["content"] if block["type"] == "text"))


def _lookup(message, query):
    """Only a unique CNINFO candidate can bind a short nickname for this prompt."""
    try:
        result = _tool_json(message)
        candidate, = result["candidates"]
        if (result["source"] == "cninfo" and isinstance(query, str) and 2 <= len(query) <= 16
                and isinstance(candidate["name"], str) and query in candidate["name"]
                and re.fullmatch(r"[0-9]{6}\.(SH|SZ)", candidate["symbol"])):
            return candidate["symbol"]
    except (KeyError, TypeError, ValueError, StopIteration, RecursionError):
        pass
    return None


def _receipt(message, symbol, *, backtest=None, scope=None):
    """Project only fixed status labels, ticker and verified public locators."""
    try:
        report = _tool_json(message)
        code = report["symbol"]
        if (not re.fullmatch(r"[0-9]{6}\.(SH|SZ)", code)
                or symbol not in (code, code[:6])):
            return None
        parts = report["sections"]
        rows = [{"label": label, "state": parts[key]["status"], "text": _STATES[parts[key]["status"]]}
                for key, label in _SECTIONS.items() if key in parts]
        if rows:
            receipt = {"symbol": code, "rows": rows, "links": list(dict.fromkeys(_links(parts, code)))}
            if "backtest" in parts:
                binding = _backtest(parts["backtest"], backtest)
                if binding:
                    receipt["backtest"] = binding
            if "queried_at" in report and "backtest" not in parts:
                from . import facts
                projected = facts.project(report)
                if projected:
                    receipt["facts"] = projected
                    if scope == "quote" and any(f["kind"] == "quote" and f["state"] in ("ok", "partial")
                                                for f in projected):
                        name = parts["quote"].get("name")
                        receipt["quote_names"] = [name] if isinstance(name, str) and 2 <= len(name) <= 24 else []
            if "originals" in parts:
                receipt["originals"] = _originals(parts["originals"],receipt["links"])
            return receipt
    except (KeyError, TypeError, ValueError, StopIteration, RecursionError):
        pass
    return None


def _launch(gpt=None, route=None):
    enabled = os.environ.get("EAL_DSH_ENABLED")
    if enabled not in (None, "1") or (not gpt and not route and enabled != "1"):
        raise RuntimeError("未开启工作台 DSH 运行时")
    if os.environ.get("EAL_DSH_PATCH"):
        raise RuntimeError("请清除自定义补丁，使用项目研究预设")
    if gpt:
        home = prepare(ROOT)
        provider, model = "openai", gpt["id"]
    elif route:
        provider, model, home = route
        if home == project_home(ROOT):
            home = prepare(ROOT)
    else:
        home = Path(os.environ.get("EAL_DSH_HOME", ""))
        provider = os.environ.get("EAL_DSH_PROVIDER", "").strip()
        model = os.environ.get("EAL_DSH_MODEL", "").strip()
    if not (home.is_absolute() and home.is_dir() and provider and model):
        raise RuntimeError("需指定专用 DSH 目录、提供方和模型")
    args = [os.environ.get("EAL_DSH_BIN", "dsh"), "--profile", "sdk-preset"]
    reserved = {Path.home(), Path.home() / ".dsh", ROOT, ROOT / ".dsh"}
    if home.is_symlink() or home.resolve() in {p.resolve() for p in reserved}:
        raise RuntimeError("请指定独立 DSH 目录")
    # Credentials belong to the dedicated DSH installation. Never inherit the
    # workbench's environment wholesale (API keys, browser token, etc.).
    env = {k: os.environ[k] for k in ("PATH", "TMPDIR", "LANG", "TZ") if k in os.environ}
    env.update(HOME=str(home), DSH_HOME=str(home), DSH_PRIMARY_RUNTIME="")
    params = {"cwd": str(ROOT), "approvalRequests": True, "provider": provider, "model": model}
    return args, env, params


async def _monitor(reader, ready, marker):
    # Drain diagnostics without relaying sensitive configuration or tool arguments.
    while True:
        line = await reader.readline()
        if not line:
            return
        if line.strip() == marker:
            ready.set()


def _count(value):
    return type(value) is int and 0 <= value <= 2**53 - 1


_TOKEN_FIELDS = ("input_tokens", "output_tokens", "uncached_input_tokens", "cache_read_tokens", "cache_write_tokens")


def token_counts(row, *, limit=2**53 - 1):
    """Only expose counts. DSH input, cache reads and cache writes are disjoint."""
    counts = [row.get(name) for name in _TOKEN_FIELDS]
    # Never treat malformed fields as absent and "recover" them by subtraction.
    if any(v is not None and (not _count(v) or v > limit) for v in counts):
        counts = [None] * len(counts)
    incoming, outgoing, source, read, write = counts
    inferred_read = read is not None and row.get("cache_read_inferred") is True
    inferred_write = write is not None and row.get("cache_write_inferred") is True
    # The pi-ai adapter omits zero cache buckets. Restore only a unique solution
    # to the balance equation. This also works for pre-M35 aggregate records.
    if incoming is not None:
        remainder = incoming - (source or 0) - (read or 0) - (write or 0)
        if remainder < 0 or (None not in (source, read, write) and remainder):
            read = write = source = None
            inferred_read = inferred_write = False
        elif source is not None and (read is not None or write is not None or remainder == 0):
            if read is None:
                read, inferred_read = remainder, True
            if write is None:
                write, inferred_write = remainder, True
    known = read is not None and incoming is not None
    return {"input_tokens": incoming, "output_tokens": outgoing, "uncached_input_tokens": source,
            "cache_read_tokens": read, "cache_write_tokens": write,
            "cache_read_inferred": inferred_read, "cache_write_inferred": inferred_write,
            "non_hit_input_tokens": incoming - read if known else None,
            "cache_hit_pct": round(100 * read / incoming, 2) if known and incoming else None}


def _attempt_tokens(data):
    """DSH reports uncached input, cache buckets, and output including reasoning."""
    sample = data.get("usage")
    if sample is None:
        # Failed attempts may have no top-level usage. Stream samples are
        # cumulative, so only the final packed usage chunk counts.
        stream = data.get("stream")
        if not isinstance(stream, list):
            return None
        for row in reversed(stream):
            chunk = row.get("chunk") if isinstance(row, dict) and row.get("type") == "chunk" else None
            if isinstance(chunk, dict) and chunk.get("type") == "usage":
                sample = chunk.get("usage")
                break
    if not isinstance(sample, dict):
        return None
    source, output = sample.get("inputTokens"), sample.get("outputTokens")
    if not _count(source) or not _count(output):
        return None
    if "reasoningTokens" in sample and (not _count(sample["reasoningTokens"])
                                       or sample["reasoningTokens"] > output):
        return None
    cache = [sample[k] for k in ("cacheReadTokens", "cacheWriteTokens") if k in sample]
    if not all(map(_count, cache)):
        return None
    known = source + sum(cache) + output
    total = sample.get("totalTokens", known if len(cache) == 2 else None)
    if not _count(total) or total < known or (len(cache) == 2 and total != known):
        return None
    return token_counts({"input_tokens": total - output, "output_tokens": output, "uncached_input_tokens": source,
                         "cache_read_tokens": sample.get("cacheReadTokens"),
                         "cache_write_tokens": sample.get("cacheWriteTokens")})


def _turn_usage(attempts):
    # Never present a subtotal as the full cost of an unfinished turn.
    totals = {}
    if attempts and all(row["input_tokens"] is not None for row in attempts):
        for field in _TOKEN_FIELDS:
            values = [row[field] for row in attempts]
            if None not in values:
                totals[field] = sum(values)
        for flag in ("cache_read_inferred", "cache_write_inferred"):
            totals[flag] = any(row[flag] for row in attempts)
        if not _count(totals["input_tokens"] + totals["output_tokens"]):
            totals = {}
    return dict(token_counts(totals), attempts=attempts, cost_usd=None)


def combined_usage(calls):
    """Merge final SDK snapshots, never intermediate cumulative updates or partial totals."""
    if len(calls) == 1:
        return calls[0].copy()
    rows = [token_counts(c) for c in calls]
    if any(r["output_tokens"] is None for r in rows):
        rows = []
    result = _turn_usage(rows)
    result["attempts"] = [row for call in calls for row in call.get("attempts", [])]
    costs = [call.get("cost_usd") for call in calls]
    if costs and all(type(c) in (int, float) and 0 <= c <= 10**12 for c in costs):
        result["cost_usd"] = sum(costs)
    return result


class _Client:
    def __init__(self, process, session, emit, approve):
        self.process, self.session = process, session
        self.emit, self.approve = emit, approve
        self.sequence = 0
        self.completed = False
        self.calls = {}
        self.attempts = {}
        self.retry = 0
        self.seen_events = set()
        self.usage_seq = -1
        self.aliases = {}
        self.last_usage = None

    def _usage(self, kind, data, seq):
        # Usage is a running snapshot. A delayed start must not reset an
        # already confirmed attempt, even if its activity is new to this client.
        if _count(seq):
            if seq <= self.usage_seq:
                return
            self.usage_seq = seq
        if kind == "step/start":
            self.retry = 0
        elif kind == "llm/retry-started":
            self.retry += 1
        if kind != "turn/end":
            turn, step = data.get("turn"), data.get("step")
            valid = _count(turn) and _count(step)
            key = (turn, step, self.retry) if valid else None
            status = {"assistant/message": "done", "assistant/attempt": "failed"}.get(kind, "unknown")
            if kind == "assistant/message" and data.get("interrupted") is True:
                status = "failed"
            counts = _attempt_tokens(data) if valid and status != "unknown" else None
            self.attempts[key] = dict(counts or token_counts({}), step=step if valid else None,
                                      retry=self.retry, status=status)

        snapshot = _turn_usage(list(self.attempts.values()))
        if snapshot != self.last_usage:
            self.last_usage = snapshot
            self.emit("usage", snapshot.copy())

    async def send(self, **frame):
        line = json.dumps(dict(jsonrpc="2.0", **frame)).encode() + b"\n"
        self.process.stdin.write(line)
        await self.process.stdin.drain()

    async def answer(self, request, active):
        identity, method = request["id"], request["method"]
        if type(identity) not in (int, str):
            raise ValueError
        if method != "approval/request":
            await self.send(id=identity, error={"code": -32601, "message": "Method not found"})
            return
        params = request["params"]
        scope = _READ_ONLY.get(params.get("toolName"))
        allowed = (active and params.get("sessionId") == self.session
                   and scope is not None and await self.approve(scope) is True)
        await self.send(id=identity, result={"outcome": "allowed-once" if allowed else "rejected"})

    def event(self, params):
        if params.get("sessionId") != self.session:
            return
        event = params["event"]
        # One client per prompt. Deduplicate before budget, usage, text and tool
        # side effects. A gap, foreign session or unsequenced frame is not a replay.
        seq = event.get("seq")
        if _count(seq):
            if seq in self.seen_events:
                return
            self.seen_events.add(seq)
        kind, data = event["type"], event["data"]
        if kind in ("step/start", "llm/retry-started", "assistant/message", "assistant/attempt", "turn/end"):
            self._usage(kind, data, seq)
        activity = getattr(self.emit, "activity", None)
        if activity and kind in ("step/start", "llm/retry-started", "tool/call"):
            activity(tool=kind == "tool/call", model=kind != "tool/call")
        if kind == "tool/call":
            # Preserve the boundary between answers even for a redacted tool.
            name, key = data["name"], data.get("callId")
            label = name if name in _READ_ONLY else _RESEARCH.get(name, "其他工具")
            if key and (name in _RESEARCH or name == "skill"):
                try:
                    args = json.loads(data.get("arguments", "{}"))
                except (ValueError, TypeError, RecursionError):
                    args = None
                if isinstance(args, dict):
                    if name == "skill" and args.get("name") in SKILLS:
                        self.calls[key] = (name, args["name"])
                        return
                    if name in _RESEARCH:
                        fields = {
                            "mcp__equity-lab__stock_lookup": ("name",),
                            "mcp__equity-lab__stock_research": ("symbol", "scope"),
                            "mcp__equity-lab__stock_backtest": ("symbol", "strategy_id", "start", "end"),
                        }[name]
                        self.calls[key] = (name, {k: args[k] for k in fields if isinstance(args.get(k), str)})
            self.emit("tool", label)
        elif kind == "tool/result":
            message = data.get("message", {})
            call = self.calls.pop(message.get("toolCallId"), None)
            if call:
                name, identifier = call
                if data.get("error") or message.get("isError"):
                    self.emit("tool", "工具执行失败，请核对输入和服务状态")
                elif name == "skill":
                    self.emit("tool", "已加载 · " + identifier)
                elif name == "mcp__equity-lab__stock_lookup":
                    code = _lookup(message, identifier.get("name"))
                    if code:
                        self.aliases[code] = identifier["name"]
                else:
                    request = identifier if name == "mcp__equity-lab__stock_backtest" else None
                    receipt = _receipt(message, identifier.get("symbol"), backtest=request, scope=identifier.get("scope"))
                    if receipt:
                        if "quote_names" in receipt and receipt["symbol"] in self.aliases:
                            receipt["quote_names"].append(self.aliases[receipt["symbol"]])
                        self.emit("evidence", receipt)
        elif kind == "assistant/message":
            # DSH publishes completed steps. Replay only visible text and only
            # if the packed chunk boundaries reconstruct the public message.
            text = "".join(x["text"] for x in data["message"]["content"] if x["type"] == "text")
            chunks = [s for x in data.get("stream", []) if x["type"] == "text-chunks"
                      for s in x["texts"]]
            for part in chunks if "".join(chunks) == text else [text]:
                if part:
                    self.emit("delta", part)
        elif kind == "turn/end":
            if data["reason"]["kind"] != "completed":
                raise ValueError
            self.completed = True

    async def call(self, method, **params):
        self.sequence += 1
        await self.send(id=self.sequence, method=method, params=params)
        active = method in ("session/prompt", "session/wait")
        while True:
            frame = json.loads(await self.process.stdout.readline())
            if frame.get("jsonrpc") != "2.0":
                raise ValueError
            if "method" in frame:
                if "id" in frame:
                    await self.answer(frame, active)
                elif active and frame["method"] == "session.event":
                    self.event(frame["params"])
                continue
            if (type(frame.get("id")) is not int or frame["id"] != self.sequence
                    or "error" in frame or not isinstance(frame.get("result"), dict)):
                raise ValueError
            return frame["result"]

    async def initialize(self, params, resume, ready):
        hello = await self.call("initialize", **params)
        if hello["serverInfo"]["name"] != "deepseek-harness-sdk-runtime":
            raise ValueError
        # DSH may still initialize if a non-critical plugin failed to load.
        await asyncio.wait_for(ready.wait(), 5)
        if resume is not None:
            await self.call("session/resume", sessionId=self.session)

    async def turn(self, prompt):
        receipt = await self.call("session/prompt", sessionId=self.session,
                                  contentBlocks=[{"type": "text", "text": prompt}])
        if not isinstance(receipt["messageId"], str) or not receipt["messageId"]:
            raise ValueError
        self.emit("session", self.session)
        await self.call("session/wait", sessionId=self.session)
        if not self.completed:
            raise ValueError

    async def shutdown(self):
        await self.call("shutdown")
        self.process.stdin.close()
        if await self.process.wait() != 0:
            raise ValueError


async def run(prompt: str, resume: str | None, emit, approve, *, timeout=900, gpt=None, route=None,
              probe=False, review=False, agent_id=None, pool=None) -> None:
    """Run a single user prompt, keeping DSH session history in its own home."""
    if not prompt.strip() or (resume is not None and not _NAME.fullmatch(resume)):
        raise ValueError("无效的 DSH 输入或会话编号")
    if probe and (resume is not None or not re.fullmatch(r"不要调用工具。请仅回复 EAL_[0-9a-f]{8}", prompt)):
        raise ValueError("连通测试只允许新会话中的固定请求")
    if review and (probe or resume is not None or not prompt.startswith("投研评审：")
                   or not prompt[len("投研评审："):].strip()):
        raise ValueError("投研评审只允许新会话中的独立评审请求")
    from .preset import build_patch
    args, env, params = _launch(gpt, route) if gpt or route else _launch()
    root = ROOT / "tmp"
    if root.is_symlink():
        raise ValueError("临时目录不能是软链接")
    root.mkdir(mode=0o700, exist_ok=True)
    digest = hashlib.sha256(prompt.encode()).hexdigest() if review else None
    overlay = build_patch(ROOT, gpt=gpt, probe=probe, review_sha256=digest, agent_id=agent_id,
                          quote_only=getattr(emit, "quote_only", False) is True,
                          preview_only=getattr(emit, "preview_only", False) is True,
                          limits=getattr(emit, "limits", None))
    if pool is not None and not (probe or review):
        session = resume or "session-" + uuid4().hex
        await _transport(asyncio.wait_for(
            pool.turn(session, resume, root, overlay, args, env, params, prompt, emit, approve), timeout))
        return
    with TemporaryDirectory(dir=root, prefix="dsh-") as temp:
        if probe or review:
            workspace = Path(temp) / "empty"
            workspace.mkdir()
            params["cwd"] = str(workspace)
        patch = Path(temp) / "research.patch.yml"
        patch.write_text(overlay, encoding="utf-8")
        env["TMPDIR"] = temp
        await _transport(_execute(
            args + ["--patch", str(patch)], env, params, prompt, resume, emit, approve, timeout,
            probe=probe, review=review))


async def _transport(operation):
    try:
        await private_result(operation)
    except (ProviderFailure, TimeoutError):
        raise RuntimeError("DSH 会话运行失败") from None


async def _reap(process, monitor):
    # The SDK is launched in a new process group. An MCP child can retain the
    # pipes even after its parent has exited, so checking returncode is unsafe.
    if monitor:
        monitor.cancel()
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    if monitor:
        await asyncio.gather(monitor, return_exceptions=True)
    with suppress(asyncio.TimeoutError, ConnectionError, ProcessLookupError):
        await asyncio.wait_for(process.communicate(), 1)


async def _execute(args, env, params, prompt, resume, emit, approve, timeout, *, probe=False, review=False):
    async def deny(_):
        return False

    isolated = probe or review
    marker = b"EAL_REVIEW_READY_V1" if review else b"EAL_PROBE_READY_V1" if probe else b"EAL_POLICY_READY_V1"
    process = await asyncio.create_subprocess_exec(
        *args, env=env, cwd=params["cwd"] if isolated else None, start_new_session=True, limit=8 * 1024 * 1024,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE)
    ready = asyncio.Event()
    monitor = asyncio.create_task(_monitor(process.stderr, ready, marker))
    try:
        client = _Client(process, resume or "session-" + uuid4().hex, emit, deny if isolated else approve)

        async def once():
            await client.initialize(params, resume, ready)
            await client.turn(prompt)
            await client.shutdown()

        await asyncio.wait_for(once(), timeout)
    finally:
        await _reap(process, monitor)
