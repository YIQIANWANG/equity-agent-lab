"""Single-use document generation through the isolated, tool-free DSH preset."""
import asyncio
import sqlite3
import time

from ..backtest.data import fingerprint
from . import agents, models
from .external import ProviderFailure, private_result
from .store import Conflict

_TIMEOUT = 180
_LIMIT = 32000
_PREFIX = "投研评审："
_WRITERS = {"chat": agents.DEFAULT_AGENT, "stock": "equity-research", "strategy": "strategy-research"}


async def generate(chat, *, role, key, prompt, authorized, model_id=None) -> str:
    """The caller supplies a stable key per authorization, including HTTP retries."""
    if authorized is not True:
        raise ValueError("请先核对材料并授权本次模型调用")
    if (role not in _WRITERS or not isinstance(key, str) or not key.strip()
            or not isinstance(prompt, str) or not prompt.removeprefix(_PREFIX).strip()):
        raise ValueError("请核对用途、请求编号和待分析材料")
    route = chat.catalog.resolve(chat.catalog.model_for(_WRITERS[role]) if model_id is None else model_id)
    # Both the runtime and the DSH hook validate this prefix and the exact input.
    if not prompt.startswith(_PREFIX):
        prompt = _PREFIX + prompt
    request = "writing/" + fingerprint(key)
    try:
        chat.store.put("turns", request, {"digest": fingerprint([role, route.id, prompt])})
    except Conflict:
        raise Conflict("该请求已受理，请检查已有结果与用量，系统不会自动重发") from None
    except sqlite3.Error:
        raise ValueError("无法记录请求，未调用模型") from None

    started, status, size = time.monotonic(), "error", 0
    parts, usage = [], {}

    async def deny(_):
        return False

    def emit(kind, data):
        nonlocal size
        if kind == "delta":
            size += len(data)
            if size > _LIMIT:
                raise ValueError
            parts.append(data)
        elif kind == "usage":
            usage.update(data)
        elif kind != "session":
            raise ValueError

    async def invoke():
        run = chat.run or route.runner(review=True)
        await asyncio.wait_for(run(prompt, None, emit, deny), timeout=_TIMEOUT)

    try:
        with chat.catalog.hold_writer(route.id):
            await private_result(invoke())
        result = "".join(parts).strip()
        if not result:
            raise ValueError
        status = "done"
        return result
    except asyncio.CancelledError:
        status = "cancelled"
        raise
    except asyncio.TimeoutError:
        raise ValueError("调用超时，请核对用量，不会自动重发") from None
    except (ProviderFailure, ValueError, TypeError):
        raise ValueError("模型调用失败或输出无效，请核对用量与材料") from None
    finally:
        try:
            models.record(chat.catalog, route, role, started, status, usage, request)
        except (ValueError, sqlite3.Error):
            if status != "cancelled":
                raise ValueError("模型可能已计费，用量记录失败，不会自动重发") from None
