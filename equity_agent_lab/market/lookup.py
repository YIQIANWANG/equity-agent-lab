"""Resolve a short A-share name against CNINFO, never accept a URL or a path."""
import re

from .common import DataError, fetch_json, parse_symbol

_SEARCH = "https://www.cninfo.com.cn/new/information/topSearch/query"
_SHORT = re.compile(r"(?=[^\n]*[\u4e00-\u9fff])[\u4e00-\u9fffA-Za-z0-9*ＡＢ－-]{2,16}")


def lookup(name: str) -> list[dict]:
    if not isinstance(name, str):
        raise DataError("请输入证券简称或代码")
    if _SHORT.fullmatch(name):
        code, query = None, name
    else:
        code = parse_symbol(name).code
        query = code
    rows = fetch_json(_SEARCH, form={"keyWord": query, "maxNum": 10},
                      referer="https://www.cninfo.com.cn/")
    if not isinstance(rows, list):
        raise DataError("证券索引不可用")
    matches = {}
    for item in rows[:10]:
        if not isinstance(item, dict) or not re.fullmatch("[0-9]{6}", str(item.get("code"))):
            continue
        try:
            stock = parse_symbol(item["code"])
        except DataError:
            continue
        short = item.get("zwjc")
        if not isinstance(short, str) or not _SHORT.fullmatch(short):
            continue
        if (stock.code != code if code else query not in short):
            continue
        category = item.get("category")
        if category and category not in ("A股", "A", "沪深A股"):
            continue
        if matches.setdefault(stock.canonical, short) != short:
            raise DataError("同一证券代码对应多个简称，请核对")
    return [{"symbol": s, "name": n} for s, n in matches.items()]
