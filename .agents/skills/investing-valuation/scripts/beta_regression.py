#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""β 实证回归 v2（估值卡口径）：个股 vs 对标指数 的日收益率 β。
特性：分页拉取（突破单次 640 根上限，长窗口可用）；多窗口一次全报；--out 结构化输出。
用法：
  python3 beta_regression.py                                  # 默认 宁德时代 vs 沪深300
  python3 beta_regression.py --stock hk09987 --index hkHSI    # 百胜 vs 恒指
对标指数惯例：A股→sh000300；港股→hkHSI（美股标的首次遇及时确认）。
注意：腾讯 qfq 对港股无效（≈未复权，收益率仍可用）；窗口按交易日近似（1年≈250）。
"""
import argparse, json, sys, time, urllib.request
from datetime import datetime, timedelta

import numpy as np

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}
KBASE = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"

def fetch_page(code, end=None, count=640):
    for attempt in range(3):
        try:
            u = (f"{KBASE}?param={code},day,,{end},{count},qfq" if end
                 else f"{KBASE}?param={code},day,,,{count},qfq")
            req = urllib.request.Request(u, headers=UA)
            d = json.loads(urllib.request.urlopen(req, timeout=25).read())
            node = d["data"][code]
            rows = node.get("qfqday") or node.get("day") or []
            return [(r[0], float(r[2])) for r in rows]
        except Exception:
            if attempt == 2:
                raise
            time.sleep(1.5)

def fetch_all(code, max_pages=16):
    """分页向历史延伸直至拉完（单次上限 640 根）。"""
    seen, end = {}, None
    for _ in range(max_pages):
        rows = fetch_page(code, end)
        if not rows:
            break
        before = len(seen)
        for dt, c in rows:
            seen.setdefault(dt, c)
        earliest = rows[0][0]
        if len(rows) < 640 or len(seen) == before:   # 到尾或不再前进
            break
        end = (datetime.strptime(earliest, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
        time.sleep(0.4)
    return sorted(seen.items())

def reg(da, db, sub):
    ra = np.array([da[sub[i]] / da[sub[i-1]] - 1 for i in range(1, len(sub))])
    rb = np.array([db[sub[i]] / db[sub[i-1]] - 1 for i in range(1, len(sub))])
    beta = np.cov(ra, rb, ddof=1)[0, 1] / np.var(rb, ddof=1)
    r2 = np.corrcoef(ra, rb)[0, 1] ** 2
    return beta, r2, len(ra)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stock", default="sz300750")
    ap.add_argument("--index", default="sh000300")
    ap.add_argument("--out", help="结构化结果输出（JSON）")
    args = ap.parse_args()

    print(f"拉取 {args.stock} ...")
    a = fetch_all(args.stock)
    print(f"  {len(a)} 根: {a[0][0]} ~ {a[-1][0]}")
    print(f"拉取 {args.index} ...")
    b = fetch_all(args.index)
    print(f"  {len(b)} 根: {b[0][0]} ~ {b[-1][0]}")

    da, db = dict(a), dict(b)
    common = sorted(set(da) & set(db))
    print(f"对齐 {len(common)} 个交易日: {common[0]} ~ {common[-1]}")

    out = {"stock": args.stock, "index": args.index, "aligned_days": len(common),
           "range": [common[0], common[-1]], "windows": {}}
    print("\n== β（日收益，前复权） ==")
    for label, n in (("近半年", 120), ("近1年", 250), ("近2年", 500),
                     ("近3年", 750), ("近5年", 1250), ("上市以来", None)):
        sub = common if n is None or len(common) <= n else common[-n:]
        beta, r2, cnt = reg(da, db, sub)
        out["windows"][label] = {"beta": beta, "r2": r2, "days": cnt,
                                 "range": [sub[0], sub[-1]]}
        print(f"{label}: β={beta:.2f}  R²={r2:.2f}  ({cnt} 天)  [{sub[0]} ~ {sub[-1]}]")

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        print(f"\n已写入: {args.out}")

if __name__ == "__main__":
    main()
