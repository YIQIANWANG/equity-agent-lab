#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PDF 逐页文本提取 → pages.jsonl（每行 {"page": n, "text": "..."}）+ 可选全文 txt（含分页标记）

用法:
  python3 extract_pages.py <pdf_path> <out_jsonl> [out_txt]

依赖: PyMuPDF (import pymupdf / 兼容旧版 import fitz)
提取后必须人工/程序检查跨页断表与扫描页；文本为空不代表公司未披露。
"""
import sys, json, os

try:
    import pymupdf as fitz
except ImportError:
    import fitz


def main(pdf_path, out_jsonl, out_txt=None):
    doc = fitz.open(pdf_path)
    os.makedirs(os.path.dirname(os.path.abspath(out_jsonl)), exist_ok=True)
    empty_pages = []
    with open(out_jsonl, "w", encoding="utf-8") as f:
        for i, page in enumerate(doc, 1):
            t = page.get_text("text")
            if not t.strip():
                empty_pages.append(i)
            f.write(json.dumps({"page": i, "text": t}, ensure_ascii=False) + "\n")
    if out_txt:
        with open(out_txt, "w", encoding="utf-8") as g:
            for i, page in enumerate(doc, 1):
                g.write(f"\n=== PAGE {i} ===\n" + page.get_text("text"))
    print(json.dumps({"pdf": os.path.abspath(pdf_path), "pages": doc.page_count,
                      "out_jsonl": os.path.abspath(out_jsonl),
                      "empty_pages": empty_pages}, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
