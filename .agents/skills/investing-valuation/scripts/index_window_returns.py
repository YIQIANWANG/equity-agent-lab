#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""指数跨窗口年化回报（体感校准 / ERP 讨论用）。
baostock 月线 → 年末收盘 → 逐窗口年化：价格口径 + 含息近似（+2%/年股息）。
用法: python3 index_window_returns.py   # 改顶部 CODES / WINDOWS 即用
注意: 含息为粗算，引用时必须标注口径；行情截止日动态取今天。
"""
from datetime import date
import baostock as bs
import pandas as pd

CODES = {"sh.000001": "上证综指", "sh.000300": "沪深300"}
WINDOWS = [(2012, 2022), (2013, 2022), (2015, 2025), (2005, 2025)]
DIV_YIELD = 0.02  # 含息近似的年均股息率


def year_end_closes(code):
    rs = bs.query_history_k_data_plus(
        code, "date,close", start_date="2000-01-01",
        end_date=date.today().isoformat(), frequency="m", adjustflag="3")
    rows = []
    while rs.next():
        rows.append(rs.get_row_data())
    df = pd.DataFrame(rows, columns=["date", "close"])
    df["close"] = df["close"].astype(float)
    df["y"] = df["date"].str[:4]
    return df[df["date"].str[5:7] == "12"].groupby("y")["close"].last()


def main():
    lg = bs.login()
    assert lg.error_code == "0", f"baostock login failed: {lg.error_msg}"
    for code, name in CODES.items():
        dec = year_end_closes(code)
        print(f"\n== {name} 年末收盘（近 10 年） ==")
        print(dec.tail(10).round(2).to_string())
        for y1, y2 in WINDOWS:
            a, b = dec.get(str(y1)), dec.get(str(y2))
            if a is None or b is None:
                print(f"{y1}->{y2}: 缺年末数据，跳过")
                continue
            n = y2 - y1
            r = (b / a) ** (1 / n) - 1
            print(f"{y1}->{y2} ({n}y): 价格 {r:.2%}/年 | "
                  f"含息近似 {(1 + r) * (1 + DIV_YIELD) - 1:.2%}/年 | 累计 {b / a - 1:+.1%}")
    bs.logout()


if __name__ == "__main__":
    main()
