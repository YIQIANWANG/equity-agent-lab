#!/usr/bin/env python3
"""中文 PDF 文本验证：提取 → NFKC 归一化 → U+2E80-2EFF 部首补充区手动映射 → 关键词/数字检查。

用法:
  python3 verify_pdf_cjk.py <pdf路径> <关键词1> <关键词2> ...
  （提取后端优先 pymupdf；没有 pymupdf 时退回 pdfplumber，
    都没有则提示 `uv run --with pymupdf python3 ...`）

背景: Chrome 渲染的中文 PDF 被 pdfplumber 提取时会把汉字映射成康熙部首兼容字符
(U+2F00-2FDF) 与部首补充区字符 (U+2E80-2EFF)，且字符间插入空格。
NFKC 只覆盖 U+2F00 区，U+2E80-2EFF 必须手动映射——否则"贝叶斯"匹配 ✗ 是假警报。
"""
import re
import sys
import unicodedata


def extract_text(pdf_path: str) -> str:
    """提取全文。优先 pymupdf，退回 pdfplumber。"""
    try:
        import pymupdf
        with pymupdf.open(pdf_path) as doc:
            return "\n".join(page.get_text() for page in doc)
    except ImportError:
        pass
    try:
        import pdfplumber
    except ImportError:
        print(
            "提取后端缺失：需要 pymupdf 或 pdfplumber。\n"
            "  装一个：pip install pymupdf\n"
            "  或临时跑：uv run --with pymupdf python3 verify_pdf_cjk.py <pdf> <关键词...>",
            file=sys.stderr,
        )
        sys.exit(3)
    parts = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            parts.append(page.extract_text() or "")
    return "\n".join(parts)


# U+2E80-2EFF 部首补充区手动映射（NFKC 不覆盖）
RADICAL_EXT = {
    "⻉": "贝", "⻛": "风", "⻔": "门", "⻅": "见", "⻋": "车", "⻜": "飞",
    "⻝": "食", "⻢": "马", "⻦": "鸟", "⻥": "鱼", "⻨": "麦", "⻪": "面",
    "⻰": "龙", "⻳": "龟", "⻘": "青", "⻓": "长", "⻄": "西", "⻆": "角",
    "⻚": "页", "⻤": "鬼", "⻧": "卤", "⻩": "黄", "⻬": "齐", "⻭": "齿",
    "⻍": "辶", "⻌": "辶", "⻎": "辶", "⻏": "阝", "⻐": "阝", "⻑": "长",
    "⻒": "长", "⻕": "门", "⻖": "阝", "⻗": "雨", "⻙": "韦", "⻟": "食",
    "⻠": "食", "⻡": "食", "⻯": "冁", "⻱": "龟", "⻲": "龟",
}


def normalize(text: str) -> str:
    text = re.sub(r"\s+", "", text)
    text = unicodedata.normalize("NFKC", text)  # U+2F00 康熙部首区自动转标准汉字
    for k, v in RADICAL_EXT.items():            # U+2E80-2EFF 手动补映射
        text = text.replace(k, v)
    return text


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    pdf_path = sys.argv[1]
    keywords = sys.argv[2:]
    text = extract_text(pdf_path)
    norm = normalize(text)
    print(f"提取字符数: {len(norm)}")
    ok = 0
    for kw in keywords:
        hit = kw in norm
        ok += hit
        print(("✓" if hit else "✗"), kw)
    print(f"--- {ok}/{len(keywords)} 通过 ---")
    sys.exit(0 if ok == len(keywords) else 1)


if __name__ == "__main__":
    main()
