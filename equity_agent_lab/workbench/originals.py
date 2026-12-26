"""Bounded CNINFO attachment verification. Only fixed labels and locations leave the parser."""
import hashlib
import io
import json
import re
import subprocess
import sys
import unicodedata
from datetime import date, datetime
from http.client import HTTPSConnection
from pathlib import Path

MAX_PDFS = 3
MAX_BYTES = 8 * 1024 * 1024
MAX_PAGES = 12
_HOST = "static.cninfo.com.cn"
_PDF = re.compile(r"https://static\.cninfo\.com\.cn(/finalpage/([0-9]{4}-[0-9]{2}-[0-9]{2})/[0-9]{1,24}\.(?i:pdf))")
_DETAIL = re.compile(r"https://www\.cninfo\.com\.cn/new/disclosure/detail\?stockCode=([0-9]{6})"
                     r"&announcementId=[0-9]{1,24}&orgId=[a-zA-Z0-9]{1,64}&announcementTime=([0-9-]{10})")
_CORRECTIONS = ("更正", "勘误", "差错", "修正", "修订")
_TERMS = (*_CORRECTIONS, "年度报告", "半年度报告", "季度报告", "业绩", "营业收入", "净利润", "现金流量",
          "利润分配", "权益分派", "派息", "分红", "回购", "增持", "减持", "董事会", "监事会", "股东",
          "关联交易", "风险", "担保", "募集资金", "问询函", "诉讼", "审计", "投资者关系", "重大事项")
_CODE = re.compile(r"(?:证券|股票|公司|A股)代码[:：]?([0-9]{6})(?![0-9])"
                   r"|(?:STOCK|SECURITY)CODE:?([0-9]{6})(?![0-9])")


def _download(path):
    if not _PDF.fullmatch("https://" + _HOST + path):
        raise ValueError
    conn = HTTPSConnection(_HOST, timeout=6)
    try:
        conn.request("GET", path, headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity",
                                           "Referer": "https://www.cninfo.com.cn/"})
        response = conn.getresponse()
        if response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity":
            raise ValueError
        payload = response.read(MAX_BYTES + 1)
        if not payload.startswith(b"%PDF-") or len(payload) > MAX_BYTES:
            raise ValueError
        return payload
    finally:
        conn.close()


def _mentions(text, term):
    if term == "年度报告":
        return re.search(r"(?<!半)年度报告", text) is not None
    return term in text


def _scan(payload, code):
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(payload), strict=True)
    if reader.is_encrypted:
        raise ValueError
    count = len(reader.pages)
    if not count:
        raise ValueError
    codes, matches = set(), {}
    code_pages = []
    for page in range(1, min(count, MAX_PAGES) + 1):
        text = unicodedata.normalize("NFKC", reader.pages[page - 1].extract_text())
        text = "".join(text.split()).upper()
        if page <= 2:
            issuers = {a or b for a, b in _CODE.findall(text)}
            codes.update(issuers)
            if code in issuers:
                code_pages.append(page)
        for term in _TERMS:
            if _mentions(text, term):
                matches.setdefault(term, []).append(page)
    return {"conflict": bool(codes - {code}), "code_pages": code_pages, "locations": matches,
            "scanned_pages": min(count, MAX_PAGES), "truncated": count > MAX_PAGES}


def _worker(path, code):
    # A stalled HTTP peer or expensive object graph cannot outlive the parent
    # timeout. No PDF bytes, extracted text or provider messages travel back.
    from pypdf.errors import PyPdfError

    payload = _download(path)
    digest = hashlib.sha256(payload).hexdigest()
    try:
        return dict(sha256=digest, **_scan(payload, code))
    except (PyPdfError, ValueError, TypeError, OSError, ArithmeticError, LookupError, RecursionError):
        return {"sha256": digest}


def _inspect(path, code):
    proc = subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).resolve()), path, code],
                          env={}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          timeout=12, check=True)
    return json.loads(proc.stdout)


def _item(row, code, start, end):
    from .disclosure_research import _title

    day = date.fromisoformat(row["date"])
    url, title = row["url"], _title(row["title"])
    if (day.isoformat() != row["date"] or not start <= day <= end or not title
            or not isinstance(url, str) or len(url) > 320):
        raise ValueError
    pdf, detail = _PDF.fullmatch(url), _DETAIL.fullmatch(url)
    if not pdf and (not detail or (detail[1], detail[2]) != (code, row["date"])):
        raise ValueError
    item = {"title": title, "date": row["date"], "available_on": row["date"], "url": url, "pages": [], "code_pages": [],
            "keywords": [], "locations": {}, "state": "index_only", "sha256": None, "scanned_pages": 0, "truncated": False,
            "correction": any(key in title for key in _CORRECTIONS), "reason": "仅有公告详情索引"}
    if not pdf:
        return item
    folder = date.fromisoformat(pdf[2])
    if folder != day:
        if folder > end:
            item["state"] = "conflict"
        item["reason"] = "附件路径日期与披露日不同，未取原件"
        return item
    try:
        result = _inspect(pdf[1], code)
    except (OSError, subprocess.SubprocessError, ValueError):
        item["reason"] = "原件不可用、超限或读取超时"
        return item
    item["sha256"] = result["sha256"]
    if "locations" not in result:
        item["reason"] = "原件无法解析或已加密"
        return item
    matches = result["locations"]
    item.update(scanned_pages=result["scanned_pages"], truncated=result["truncated"])
    if result["conflict"]:
        item.update(state="conflict", reason="原件前两页出现其他证券代码，须人工核对")
    elif not result["code_pages"]:
        item["reason"] = "前两页未识别目标证券代码，可能为扫描件"
    else:
        item["code_pages"] = result["code_pages"]
        item["correction"] |= any(key in matches for key in _CORRECTIONS)
        topics = [key for key in matches if _mentions("".join(title.split()), key)]
        if not topics:
            item["reason"] = "原件未找到与标题相符的主题词"
        else:
            pages = sorted({page for key in topics for page in matches[key]})
            item.update(state="verified", keywords=topics, pages=pages, locations=matches,
                        reason="代码和标题主题词已定位，具体事实仍需复核")
    return item


def check(symbol: str, start: date, end: date, *, index=None) -> dict:
    from ..market.common import SHANGHAI
    from . import disclosure_research

    info = disclosure_research._base(symbol, end, "cninfo", start)
    if type(start) is not date:
        raise ValueError("公告原件核对需要起始日")
    if index is None:
        index = disclosure_research.announcements(info["symbol"], start, end)
    warnings = [("以巨潮披露自然日标注可得日，日内时点未知。指纹对应本次取得的版本，不能证明历史版本未变。"
                "页码从 1 开始，仅核对代码及主题词，不代表核实财务数字。")]
    rows = index.get("items")
    if not isinstance(rows, list) or any(index.get(key) != value for key, value in info.items()):
        rows = []
    truncated = bool(index.get("truncated")) or len(rows) > MAX_PDFS
    items = []
    for row in rows[:MAX_PDFS]:
        try:
            items.append(_item(row, info["symbol"][:6], start, end))
        except (KeyError, ValueError, TypeError):
            warnings.append("已排除日期、标题或来源不符的记录。")
    if not items:
        warnings.append("未取得可核对的公告索引，不表示没有公告。")
    if truncated or any(x["truncated"] for x in items):
        warnings.append(f"范围有限，最多核对最新 {MAX_PDFS} 条，每份仅检索前 {MAX_PAGES} 页。")
    if any(x["state"] != "verified" for x in items):
        warnings.append("存在未核实或冲突条目，查看各项原因并核对原件。")
    if any(x["correction"] for x in items):
        warnings.append("发现更正或修订线索，原披露及受影响期间需重新核对。")
    if index.get("status") != "ok":
        warnings.append("公告索引存在缺口、冲突或未能核实。")
    return dict(info, fetched_at=datetime.now(SHANGHAI).isoformat(timespec="seconds"),
                status="unavailable" if not items else "partial" if len(warnings) > 1 else "ok",
                warnings=warnings, truncated=truncated, items=items)


def _limits():
    if sys.platform == "win32":
        return
    import resource

    limits = {resource.RLIMIT_CPU: 6}
    if sys.platform == "linux":
        limits[resource.RLIMIT_AS] = 512 * 1024 * 1024
    for key, desired in limits.items():
        soft, hard = resource.getrlimit(key)
        cap = min(n for n in (desired, soft, hard) if n != resource.RLIM_INFINITY)
        resource.setrlimit(key, (cap, hard))


if __name__ == "__main__":
    _limits()
    print(json.dumps(_worker(*sys.argv[1:])))
