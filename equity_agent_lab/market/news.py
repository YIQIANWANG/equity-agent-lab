"""One fixed Eastmoney search. Never follow redirects or request an article."""
import json
import re
from http.client import HTTPSConnection
from urllib.parse import urlencode

from .common import DataError
from .lookup import _SHORT

PAGE_SIZE = 30
_LIMIT = 1024 * 1024


def search(name: str) -> list:
    if not _SHORT.fullmatch(name):
        raise DataError("请使用核验过的证券简称")
    kind = "cmsArticleWebOld"
    query = {
        "keyword": name, "uid": "", "type": [kind], "client": "web", "clientType": "web",
        "clientVersion": "curr", "param": {kind: {
            "searchScope": "default", "sort": "time", "pageIndex": 1,
            "pageSize": PAGE_SIZE, "preTag": "<em>", "postTag": "</em>",
        }},
    }
    params = urlencode({"cb": "cb", "param": json.dumps(query, ensure_ascii=False)})
    conn = HTTPSConnection("search-api-web.eastmoney.com", timeout=10)
    try:
        conn.request("GET", "/search/jsonp?" + params, headers={
            "User-Agent": "Mozilla/5.0", "Referer": "https://so.eastmoney.com/",
        })
        response = conn.getresponse()
        if response.status != 200:
            raise DataError("东财新闻索引不可用")
        raw = response.read(_LIMIT + 1)
        if len(raw) > _LIMIT:
            raise DataError("东财新闻响应超出上限")
    finally:
        conn.close()
    text = raw.decode("utf-8-sig").strip()
    wrapper = re.fullmatch(r"cb\((.*)\);?", text, re.DOTALL)
    parsed = json.loads(wrapper[1] if wrapper else text)
    rows = parsed["result"][kind]
    if not isinstance(rows, list) or len(rows) > PAGE_SIZE or not all(isinstance(r, dict) for r in rows):
        raise DataError("东财新闻索引格式异常")
    return [{k: row.get(k) for k in ("date", "title", "url")} for row in rows]
