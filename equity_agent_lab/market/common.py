"""Shared identifiers and read-only, memory-only transport for public sources."""

import json
import re
import time
from dataclasses import dataclass
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo


SHANGHAI = ZoneInfo("Asia/Shanghai")
MAX_BYTES = 8 * 1024 * 1024


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


# Provider endpoints are fixed in code. A redirect cannot expand that boundary.
urlopen = build_opener(_NoRedirect()).open


class DataError(ValueError):
    """Source or validation error whose message is safe to show to the caller."""


class HTTPStatusError(DataError):
    def __init__(self, host, status):
        super().__init__(f"{host} 返回 HTTP {status}")
        self.status = status


@dataclass(frozen=True)
class Symbol:
    code: str
    exchange: str

    @property
    def canonical(self) -> str:
        return f"{self.code}.{self.exchange}"

    @property
    def vendor(self) -> str:
        return self.exchange.lower() + self.code


def parse_symbol(value: str) -> Symbol:
    if not isinstance(value, str):
        raise DataError("证券代码须用字符串，保留前导零")
    match = re.fullmatch(r"(SH|SZ)?([0-9]{6})(?:\.(SH|SZ))?", value.strip().upper())
    if not match or (match[1] and match[3]):
        raise DataError("证券代码应形如 600519、sh600519 或 600519.SH")
    code = match[2]
    if code.startswith(("600", "601", "603", "605", "688")):
        exchange = "SH"
    elif code.startswith(("000", "001", "002", "003", "300", "301")):
        exchange = "SZ"
    else:
        raise DataError("当前仅支持沪深 A 股个股代码")
    if (match[1] or match[3] or exchange) != exchange:
        raise DataError("证券代码与交易所不匹配")
    return Symbol(code, exchange)


def fetch_bytes(url: str, *, params=None, form=None, referer=None) -> bytes:
    """Read a bounded public response. Retry one transient failure, never log the body."""
    host = urlsplit(url).hostname
    if params:
        url += ("&" if "?" in url else "?") + urlencode(params)
    headers = {"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity"}
    if referer:
        headers["Referer"] = referer
    body = urlencode(form).encode() if form is not None else None
    request = Request(url, data=body, headers=headers)
    for attempt in range(2):
        try:
            with urlopen(request, timeout=10) as response:
                raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise DataError(f"{host} 响应过大，请缩短查询区间")
            if not raw:
                raise DataError(f"{host} 返回空响应")
            return raw
        except HTTPError as error:
            error.close()
            if attempt or error.code not in (502, 503, 504):
                raise HTTPStatusError(host, error.code) from None
        except (OSError, HTTPException) as error:
            if attempt:
                raise DataError(f"{host} 连接失败（{type(error).__name__}）") from None
        time.sleep(0.3)


def fetch_json(url: str, *, params=None, form=None, referer=None):
    raw = fetch_bytes(url, params=params, form=form, referer=referer)
    try:
        result = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        raise DataError(f"{urlsplit(url).hostname} 未返回有效 JSON") from None
    if not isinstance(result, (dict, list)):
        raise DataError(f"{urlsplit(url).hostname} 响应结构异常")
    return result
