#!/usr/bin/env python3
"""校验中文财经长文：字数（多口径）、禁用词、结构标记、必需数据点。

中文长文的"字数"口径（Word 口径）= 汉字 + 中文标点 + 每个英文/数字串计 1 字。
实测经验：总字符（去空白）比 Word 口径虚高约 25-35%；纯汉字数则偏低。
任务 brief 里的字数区间一律按 Word 口径判断。

用法:
  python3 verify_chinese_article.py <file.md> [--min-words 4000] [--max-words 5000]
  python3 verify_chinese_article.py <file.md> --required "527.8 亿,847.2,57.8%,本篇要点回顾"
  python3 verify_chinese_article.py <file.md> --markers "## 本篇要点回顾,## 下期预告,不构成任何投资建议"
  # --required 项用逗号分隔；建议把任务 brief 里强制出现的数据点全部列进来
"""
import argparse
import re
import sys

BANNED = ["显然", "必然", "我认为", "我觉得", "教科书级别", "严重低估", "完美", "无可挑剔", "一定"]


def counts(text: str) -> dict:
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    cn_punct = len(re.findall(r"[，。、；：？！——“”‘’（）《》—…·]", text))
    tokens = re.findall(r"[A-Za-z0-9.%/×→@+-]+", text)  # 每个英文词/数字串计 1 字
    total_no_ws = len(re.sub(r"\s", "", text))
    return {
        "Word口径(汉字+中文标点+英文/数字串)": cjk + cn_punct + len(tokens),
        "汉字+中文标点": cjk + cn_punct,
        "纯汉字": cjk,
        "总字符(去空白)": total_no_ws,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--min-words", type=int, default=0)
    ap.add_argument("--max-words", type=int, default=0)
    ap.add_argument("--required", default="", help="逗号分隔的必需数据点/短语")
    ap.add_argument("--markers", default="## 本篇要点回顾,## 下期预告,不构成任何投资建议")
    args = ap.parse_args()

    with open(args.file, encoding="utf-8") as article:
        text = article.read()
    c = counts(text)
    for k, v in c.items():
        print(f"{k}: {v}")

    fail = False
    w = c["Word口径(汉字+中文标点+英文/数字串)"]
    if args.min_words or args.max_words:
        ok = (not args.min_words or w >= args.min_words) and (not args.max_words or w <= args.max_words)
        print(f"字数区间 [{args.min_words or '-'}, {args.max_words or '-'}]: {'OK' if ok else 'FAIL 超限'}")
        fail = fail or not ok

    hits = [b for b in BANNED if b in text]
    print(f"禁用词: {'无' if not hits else hits}")
    fail = fail or bool(hits)

    missing_markers = []
    for m in [x for x in args.markers.split(",") if x]:
        if m not in text:
            missing_markers.append(m)
    print(f"结构标记: {'OK' if not missing_markers else 'FAIL 缺失: ' + str(missing_markers)}")
    fail = fail or bool(missing_markers)

    if args.required:
        reqs = [r.strip() for r in args.required.split(",") if r.strip()]
        missing = [r for r in reqs if r not in text]
        print(f"必需数据点 {len(reqs)} 项: {'OK 全部覆盖' if not missing else 'FAIL 缺失: ' + str(missing)}")
        fail = fail or bool(missing)

    # 章节结构：压缩改稿后确认标题没有被误删
    headers = re.findall(r"^##\s+\S+", text, re.MULTILINE)
    print(f"章节标题数: {len(headers)}")
    if args.markers and "##" in args.markers:
        for h in [x.strip() for x in args.markers.split(",") if x.startswith("##")]:
            if h not in text:
                print(f"  章节缺失: {h}")

    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
