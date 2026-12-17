#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""两段式 DCF 计算器（现行参数政策 2026-11-25）
与 v1 的差异：
  1) 桥接：归母权益 = EV + 净现金 − 少数股东权益（账面近似），再 ÷ 总股本
  2) 显性期路径：起点增速线性【无缝收敛到所选永续 g】（g_end = 列 g，不留断崖）
  3) 输出结构化数字包（--out，JSON）供卡面 / 对账复用；终端继续打印可读报告
用法：
  python3 dcf_standard.py --selftest               # 历史数字与公式回归
  python3 dcf_standard.py --data p.json --out out.json
必须提供完整 --data；字段及来源要求见 ../references/valuation-policy.md。历史样例不用于补齐输入。
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import valuation_policy

HISTORICAL_EXAMPLE = {
    "company": "宁德时代",
    "currency": "元",
    "anchor": "价格锚定 2026-09-30（口径 2026-10-17）",
    "fcff0": 820.0,          # 基期 FCFF（亿元，TTM）
    "netcash": 2895.0,       # 净现金 = 货币资金 + 交易性金融资产 − 有息负债
    "minority": 346.01522,   # 少数股东权益（亿元，账面近似；桥接时扣除）
    "shares": 46.27,         # 总股本（亿股）
    "price": 291.11,         # 现价（对照 / 反向求解用）
    "rf": 0.051,             # 历史案例值，不代表当前同币种利率
    "erp": 0.051,            # 历史案例 ERP，不作默认
    "beta": 1.5068,          # 自行回归；窗口与显性期同长匹配
    "kd_pretax": 2.1148e-2,  # 税前债务成本（实际成本法）
    "tax": 0.1567,           # 有效税率
    "we": 0.899401,          # 市值权重：股权
    "wd": 0.100599,          # 市值权重：债务
    "g": 0.02,               # 历史情景 g，新计算显式传入
    "years": 5,              # 显性期主口径（按证据判定）
    "g_start": 0.18,         # 显性期起点增速（保守折减）
    "matrix_waccs": [0.07, 0.08, 0.09, 0.10, 0.11, 0.12, 0.13],
    "matrix_gs": [0.0, 0.01, 0.02, 0.03, 0.04, 0.05],
}

# ---------------- 核心公式 ----------------
def path_of(yrs, g_start, g_end):
    """显性期增速路径：线性收敛到 g_end（=所选永续 g）"""
    if yrs <= 0:
        return []
    if yrs == 1:
        return [g_end]
    return [g_start + (g_end - g_start) * i / (yrs - 1) for i in range(yrs)]

def model(P, w, g, yrs):
    """给定 WACC、永续 g、显性期年数 → 每股（含扣少股桥接）及明细"""
    if w - g < 1e-9:
        return None
    pv, f = 0.0, P["fcff0"]
    for i, gr in enumerate(path_of(yrs, P["g_start"], g), 1):
        f *= (1 + gr)
        pv += f / (1 + w) ** i
    tv = f * (1 + g) / (w - g)
    pv_tv = tv / (1 + w) ** yrs
    ev = pv + pv_tv
    equity = ev + P["netcash"] - P["minority"]
    return {"per": equity / P["shares"], "ev": ev, "pv": pv, "pv_tv": pv_tv,
            "tv_share": pv_tv / ev, "equity": equity}

def epv(P, w, g):
    """直接永续（显性期 0 年）"""
    equity = P["fcff0"] * (1 + g) / (w - g) + P["netcash"] - P["minority"]
    return equity / P["shares"]

def solve_g(P, w, yrs, target_per=None):
    """固定 WACC，求使每股=目标（默认现价）的永续 g"""
    target_ev = (target_per if target_per is not None else P["price"]) * P["shares"] \
                - P["netcash"] + P["minority"]
    lo, hi = -0.60, w - 0.002
    for _ in range(200):
        mid = (lo + hi) / 2
        m = model(P, w, mid, yrs)
        if m is None or m["ev"] > target_ev:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2

def solve_w(P, g, yrs, target_per=None):
    """固定永续 g，求使每股=目标（默认现价）的 WACC"""
    target_ev = (target_per if target_per is not None else P["price"]) * P["shares"] \
                - P["netcash"] + P["minority"]
    lo, hi = g + 0.002, 0.80
    for _ in range(200):
        mid = (lo + hi) / 2
        m = model(P, mid, g, yrs)
        if m is None or m["ev"] > target_ev:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2

def compute_all(P):
    valuation_policy.capital_cost(P, P, mode='components')
    valuation_policy.growth(P)
    if valuation_policy.number(P, 'fcff0') <= 0:
        raise ValueError('本比例增长 DCF 仅适用于正 FCFF；亏损或转正情景需逐年预测模型')
    ke = P["rf"] + P["beta"] * P["erp"]
    kd_after = P["kd_pretax"] * (1 - P["tax"])
    wacc = P["we"] * ke + P["wd"] * kd_after
    out = {"meta": dict(P), "ke": ke, "kd_after": kd_after, "wacc": wacc}

    # 主结果（主口径 years + 永续 g）
    out["main"] = model(P, wacc, P["g"], P["years"])

    # 敏感性矩阵（结构 = 主口径；行含主 WACC；列 g 决定该世界整条路径的收敛终点）
    rows = sorted(set([round(x, 8) for x in P["matrix_waccs"]] + [round(wacc, 8)]))
    cols = list(P["matrix_gs"])
    grid = []
    for w in rows:
        grid.append([None if model(P, w, g, P["years"]) is None
                     else model(P, w, g, P["years"])["per"] for g in cols])
    out["matrix"] = {"rows": rows, "cols": cols, "per": grid, "main_wacc": wacc}

    # 反向读数
    out["reverse"] = {
        "implied_g_fixed_wacc": solve_g(P, wacc, P["years"]),
        "implied_wacc_fixed_g": solve_w(P, P["g"], P["years"]),
        "implied_g_epv": solve_g(P, wacc, 0),
    }

    # EPV 扫描
    out["epv"] = {f"{g:.0%}": None if wacc <= g else epv(P, wacc, g)
                  for g in (0.0, 0.01, 0.02, 0.03, 0.04, 0.05)}

    # 显性期长度扫描
    out["scan"] = {yrs: (None if model(P, wacc, P["g"], yrs) is None else
                         {"per": model(P, wacc, P["g"], yrs)["per"],
                          "tv_share": model(P, wacc, P["g"], yrs)["tv_share"]})
                   for yrs in (0, 3, 5, 7, 10)}
    return out

def report(P, R):
    c = P.get("company", "?")
    print("=" * 72)
    print(f"DCF（显式参数情景）· {c}")
    print(f"FCFF0={P['fcff0']} | 净现金={P['netcash']} | 少数股东={P['minority']:.2f} "
          f"| 股本={P['shares']} | 价格={P['price']}")
    print(f"Ke = {P['rf']:.2%} + {P['beta']}×{P['erp']:.2%} = {R['ke']:.4%}")
    print(f"Kd税后 = {P['kd_pretax']:.4%}×(1−{P['tax']:.2%}) = {R['kd_after']:.4%}")
    print(f"WACC = {P['we']:.6f}×Ke + {P['wd']:.6f}×Kd = {R['wacc']:.4%}")
    m = R["main"]
    print(f"\n[主结果] 显性期 {P['years']} 年 · 路径 {P['g_start']:.0%}→{P['g']:.0%} · 永续 {P['g']:.0%}")
    print(f"  每股 = {m['per']:.1f} {P.get('currency','元')} | EV = {m['ev']:,.0f} "
          f"| 显性PV = {m['pv']:,.0f} | 终值PV = {m['pv_tv']:,.0f} | 终值占比 = {m['tv_share']:.0%}")
    print(f"\n[敏感性矩阵] 行=WACC，列=永续 g（每股，结构=主口径；主 WACC 已插入）")
    print("        |" + "".join(f"{g:>10.0%}" for g in R["matrix"]["cols"]))
    for w, vals in zip(R["matrix"]["rows"], R["matrix"]["per"]):
        tag = " *" if abs(w - R["wacc"]) < 1e-6 else "  "
        print(f"{w:>7.2%}{tag}|" + "".join(
            (f"{v:>10,.0f}" if v is not None else f"{'inf':>10}") for v in vals))
    rv = R["reverse"]
    print(f"\n[反向] 市值={P['price']*P['shares']:,.0f}（现价 {P['price']}）:")
    print(f"  固定 WACC={R['wacc']:.2%} 求隐含 g（主口径）:   {rv['implied_g_fixed_wacc']:+.2%}")
    print(f"  固定 g={P['g']:.2%} 求隐含要求回报（主口径）: {rv['implied_wacc_fixed_g']:.2%}")
    print(f"  直接永续口径隐含 g:                    {rv['implied_g_epv']:+.2%}")
    print(f"\n[EPV 扫描]")
    for g, v in R["epv"].items():
        print(f"  g={g:>4} → 每股 {v:.1f}" if v is not None else f"  g={g:>4} → 不适用（WACC≤g）")
    print(f"\n[显性期长度扫描]（当前 g={P['g']:.0%}）")
    for yrs, d in R["scan"].items():
        if d is None:
            print(f"  {yrs:>2} 年 → 无解")
        else:
            print(f"  {yrs:>2} 年 → 每股 {d['per']:,.0f} | 终值占比 {d['tv_share']:.0%}")

def selftest():
    """内置自检：①金丝雀（宁德 2026-10-17 存档值，独立于历史样例）②手推对拍 ③边界。"""
    checks = 0

    def near(a, b, tol, name):
        nonlocal checks
        assert abs(a - b) <= tol, f"{name}: {a} != {b} (±{tol})"
        checks += 1
        print(f"  ✓ {name}")

    # ① 金丝雀（硬编码，不随其他样例变更而失效）
    CATL = {"company": "宁德时代", "currency": "元", "anchor": "selftest",
            "fcff0": 820.0, "netcash": 2895.0, "minority": 346.01522, "shares": 46.27,
            "price": 291.11, "rf": 0.051, "erp": 0.051, "beta": 1.5068,
            "kd_pretax": 2.1148e-2, "tax": 0.1567, "we": 0.899401, "wd": 0.100599,
            "g": 0.02, "years": 5, "g_start": 0.18,
            "matrix_waccs": [0.07, 0.08, 0.09, 0.10, 0.11, 0.12, 0.13],
            "matrix_gs": [0.0, 0.01, 0.02, 0.03, 0.04, 0.05]}
    # 历史数字只作算法金丝雀；以下为测试元数据，不是重新核验的市场证据。
    CATL.update(company_type='non_financial', cashflow_currency='CNY', rf_currency='CNY',
                rf_source='synthetic historical numeric regression', erp_source='synthetic regression',
                tax_source='synthetic regression', g_source='historical numeric regression')
    R = compute_all(CATL)
    near(R["ke"], 0.1278468, 1e-6, "Ke = 12.7847%")
    near(R["wacc"], 0.1167796, 1e-6, "WACC = 11.6780%")
    near(R["main"]["per"], 317.9685, 1e-3, "主结果 317.97")
    near(R["epv"]["2%"], 241.8694, 1e-3, "EPV g2 = 241.87")
    near(R["scan"][10]["per"], 399.8899, 1e-2, "十年扫描 399.89")

    # ② 手推对拍（独立小例：每股=1、股本=1）
    Q = {"company": "t", "fcff0": 100.0, "netcash": 0.0, "minority": 0.0, "shares": 1.0,
         "price": 1.0, "rf": 0.0, "erp": 0.0, "beta": 0.0, "kd_pretax": 0.0, "tax": 0.0,
         "we": 1.0, "wd": 0.0, "g": 0.0, "years": 1, "g_start": 0.0,
         "matrix_waccs": [0.10], "matrix_gs": [0.0]}
    near(model(Q, 0.10, 0.0, 5)["per"], 1000.0, 1e-9, "手推：零增长 100/10% → 1000")
    near(model(Q, 0.10, 0.02, 1)["per"], 1275.0, 1e-9, "手推：g2% 一年 → 1275")

    # ③ 边界
    assert model(Q, 0.02, 0.02, 3) is None
    checks += 1
    print("  ✓ r=g → None")
    assert model(Q, 0.01, 0.02, 3) is None
    checks += 1
    print("  ✓ r<g → None")

    print(f"SELFTEST OK（{checks} 项通过）")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", help="完整参数 JSON 文件（含来源和币种证据）")
    ap.add_argument("--out", help="结构化数字包输出路径（JSON）")
    ap.add_argument("--selftest", action="store_true", help="运行内置自检（金丝雀＋手推对拍＋边界）")
    args = ap.parse_args()

    if args.selftest:
        selftest()
        return

    if not args.data:
        ap.error('实际估值必须提供 --data；历史示例仅供 --selftest，不补入其他公司的参数')
    with open(args.data, encoding="utf-8") as f:
        P = json.load(f)
    R = compute_all(P)
    report(P, R)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(R, f, ensure_ascii=False, indent=2)
        print(f"\n数字包已写入: {args.out}")

if __name__ == "__main__":
    main()
