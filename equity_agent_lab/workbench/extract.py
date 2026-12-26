"""Local material previews. No untrusted URLs, files or OCR text in logs or argv."""
import base64
import io
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from html.parser import HTMLParser
from http.client import HTTPSConnection
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

MAX_FILE = 8 * 1024 * 1024
MAX_HTML = 2 * 1024 * 1024
MAX_TEXT = 16000
MAX_PAGES = 30
_PNG = b"\x89PNG\r\n\x1a\n"
_SECRET = re.compile(r"(?i)(?:token|secret|passw|signature|api[_-]?key|auth|session|cookie|credential|bearer|sk-|ghp_)")


class _Page(HTMLParser):
    """Only static page text. Never run scripts or load embedded resources."""
    ignored = frozenset({"script", "style", "template", "noscript", "svg", "iframe", "form", "nav"})

    def __init__(self):
        super().__init__()
        self.lines = []
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.ignored:
            self.depth += 1

    def handle_endtag(self, tag):
        if tag in self.ignored:
            self.depth = max(0, self.depth - 1)

    def handle_data(self, data):
        if self.depth == 0 and data.strip():
            self.lines.append(" ".join(data.split()))


class _PublicHTTPS(HTTPSConnection):
    def connect(self):
        # Pin the exact vetted address while preserving the hostname for SNI and TLS.
        addresses = socket.getaddrinfo(self.host, 443, socket.AF_INET, socket.SOCK_STREAM)
        for *_, endpoint in addresses:
            address = ipaddress.ip_address(endpoint[0])
            if not address.is_global or address.is_multicast or address.is_reserved:
                raise ValueError
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as raw:
            raw.settimeout(self.timeout)
            raw.connect(addresses[0][4])
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def _web(value):
    for _ in range(4):
        if (not value.isascii() or len(value) > 500 or "\\" in value or _SECRET.search(unquote(value))
                or any(ord(c) <= 32 or ord(c) == 127 for c in value)):
            raise ValueError
        url = urlsplit(value)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.port not in (None, 443) or not re.fullmatch(r"[a-z0-9.-]+", url.hostname)
                or "." not in url.hostname or url.hostname.endswith((".local", ".localhost", ".internal"))):
            raise ValueError
        connection = _PublicHTTPS(url.hostname, timeout=6)
        try:
            connection.request("GET", url._replace(scheme="", netloc="", path=url.path or "/", fragment="").geturl(),
                               headers={"Accept": "text/html,text/plain", "Accept-Encoding": "identity"})
            response = connection.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                value = urljoin(value, response.getheader("Location"))
                continue
            mime = response.headers.get_content_type()
            if (response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity"
                    or mime not in ("text/html", "text/plain", "application/xhtml+xml")):
                raise ValueError
            payload = response.read(MAX_HTML + 1)
            if len(payload) > MAX_HTML:
                raise ValueError
            charset = response.headers.get_content_charset()
            if not charset:
                tag = re.search(rb"""charset=["']?([a-zA-Z0-9_-]+)""", payload[:4096], re.IGNORECASE)
                charset = tag[1].decode().lower() if tag else "utf-8"
            if charset not in ("utf-8", "utf8", "gbk", "gb2312", "gb18030", "big5", "ascii"):
                raise ValueError
            text = payload.decode(charset)
            if mime != "text/plain":
                parser = _Page()
                parser.feed(text)
                parser.close()
                text = "\n".join(parser.lines)
            public_ids = [part for part in url.query.split("&")
                          if re.fullmatch(r"(?:postId|articleId|id|announcementId)=[0-9]{1,24}", part, re.IGNORECASE)]
            reference = url._replace(query="&".join(public_ids), fragment="").geturl()
            return text, reference, ["仅提取网页静态文字，来源链接只保留公开文章编号等必要参数，请核对。"]
        finally:
            connection.close()
    raise ValueError


def _pdf(payload):
    import resource
    from contextlib import nullcontext

    import pypdf

    resource.setrlimit(resource.RLIMIT_CPU, (8, 8))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_DATA, (512 * 1024 * 1024,) * 2)
    limits = {key: MAX_FILE for key in ("zlib_maximum_output_length", "lzw_maximum_output_length",
                                        "run_length_maximum_output_length", "array_based_stream_maximum_output_length")}
    if hasattr(pypdf, "apply_configuration"):
        config = pypdf.apply_configuration(**{k: v for k, v in limits.items() if hasattr(pypdf.Configuration, k)})
    else:
        # pypdf 6.x before Configuration. This isolated process serves just this PDF.
        config = nullcontext()
        pypdf.filters.ZLIB_MAX_OUTPUT_LENGTH = MAX_FILE
        pypdf.filters.LZW_MAX_OUTPUT_LENGTH = MAX_FILE
        pypdf.filters.RUN_LENGTH_MAX_OUTPUT_LENGTH = MAX_FILE
    with config:
        reader = pypdf.PdfReader(io.BytesIO(payload), strict=True)
        if reader.is_encrypted:
            raise ValueError
        lines, warnings = [], []
        count = len(reader.pages)
        if count > MAX_PAGES:
            warnings.append(f"共 {count} 页，仅检查前 {MAX_PAGES} 页。")
        for number in range(1, min(count, MAX_PAGES) + 1):
            text = reader.pages[number - 1].extract_text().strip()
            if text:
                lines.append(f"第 {number} 页\n" + text[:MAX_TEXT+1])
            else:
                warnings.append(f"第 {number} 页未提取到文字，可单独上传截图。")
            if sum(map(len, lines)) > MAX_TEXT:
                break
        return "\n\n".join(lines), "本地 PDF", warnings


def _ocr(payload):
    if not payload.startswith((_PNG, b"\xff\xd8\xff")):
        raise ValueError
    if sys.platform == "darwin" and os.path.isfile("/usr/bin/swift"):
        command = ["/usr/bin/swift", str(Path(__file__).with_name("recognize.swift"))]
    elif shutil.which("tesseract"):
        command = [shutil.which("tesseract"), "stdin", "stdout", "-l", "chi_sim+eng"]
    else:
        raise ValueError
    result = subprocess.run(command, input=payload, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            env={k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR") if k in os.environ},
                            check=True, timeout=90)
    return result.stdout.decode(), "本地截图", ["文字来自 OCR，请逐项核对数字、符号和单位。"]


def extract(kind: str, value: str) -> dict:
    if kind not in ("pdf", "image", "web") or not isinstance(value, str) or not value:
        raise ValueError("请选择公开网页、PDF 或 PNG/JPEG 截图")
    if kind == "web" and len(value) > 500:
        raise ValueError("网页链接过长，请移除跟踪参数")
    if len(value) > 4 * ((MAX_FILE + 2) // 3):
        raise ValueError("请上传 8 MiB 以内的文件")
    try:
        payload = value.encode() if kind == "web" else base64.b64decode(value, validate=True)
        if len(payload) > MAX_FILE or (kind == "pdf" and not payload.startswith(b"%PDF-")):
            raise ValueError
        if kind == "image":
            text, source, warnings = _ocr(payload)
        else:
            result = subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).resolve()), kind],
                                    input=payload, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    env={}, check=True, timeout=16)
            text, source, warnings = json.loads(result.stdout)
    except (ValueError, OSError, subprocess.SubprocessError, TypeError, RecursionError):
        reason = {"web": "无法读取公开 HTTPS 页面，请核对链接、权限和内容大小",
                  "image": "截图识别失败，请检查图片或安装系统 Swift 或带中英文语言包的 Tesseract",
                  "pdf": "PDF 解析失败，请检查加密状态或缩小文档"}[kind]
        raise ValueError(reason) from None
    text = text.strip()
    if not text:
        raise ValueError("未提取到可读文字，请改用清晰截图或含文字层的 PDF")
    if len(text) > MAX_TEXT:
        warnings.append(f"材料过长，仅保留前 {MAX_TEXT} 字，请核对遗漏部分。")
    return {"text": text[:MAX_TEXT], "source": source, "warnings": warnings}


if __name__ == "__main__":
    raw = sys.stdin.buffer.read(MAX_FILE + 1)
    words, ref, issues = _pdf(raw) if sys.argv[1] == "pdf" else _web(raw.decode())
    print(json.dumps((words[:MAX_TEXT + 1], ref, issues)))
