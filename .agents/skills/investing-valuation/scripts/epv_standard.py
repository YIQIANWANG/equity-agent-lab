#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EPV 计算器 —— 标准零增长或显式增长调整情景（2026-11-25）

唯一主口径：
  企业口径 —— 正常化经营利润（五道工序）÷ WACC ＋净现金 −少数股东权益 → 每股 EPV
  g 默认 0；非零 g 必须显式给值和依据，标为增长调整情景
  （股东口径为对账备选，--caliber equity）

链路：
  ① 跨周期经营利润率（近5年均值 × 当期收入）→ 正常化 EBIT
  ② 剔一次性（逐项，可空）→ 调整后 EBIT
  ③ 税后化 ×(1−t) ｜ ④ ＋D&A ｜ ⑤ −维护性 capex → 可持续盈利 C
  标准 EPV = C/WACC；增长情景 = C×(1+g)/(WACC−g)；桥接后除以总股本
  敏感性（WACC 扫描；利润率档扫描）＋ 反推读数

WACC 与 本模块的 DCF 引擎 同一事实快照；Rf 匹配现金流币种，ERP/税率逐公司与时点取证，不设统一数值。

用法：
  python3 epv_standard.py --selftest           # 公式演示，不读取实时资料
  python3 epv_standard.py --data facts.json --out out.json
  python3 epv_standard.py --selftest           # Fraction 精确对拍
  python3 epv_standard.py --data facts.json --caliber equity   # 股东口径（对账）
"""
from __future__ import annotations
import argparse
import json
from fractions import Fraction

HISTORICAL_DEMO = {
    "company": "演示算例（非真实公司）",
    "currency": "元",
    "anchor": "历史演示数据（不作输入默认）",
    "caliber": "enterprise",                # enterprise（主口径）| equity（对账备选）
    "history": [
        {"year": 2021, "revenue": 100.0, "ebit": 20.0, "net_income": 10.0},
        {"year": 2022, "revenue": 120.0, "ebit": 24.0, "net_income": 12.0},
        {"year": 2023, "revenue": 140.0, "ebit": 28.0, "net_income": 14.0},
        {"year": 2024, "revenue": 160.0, "ebit": 32.0, "net_income": 16.0},
        {"year": 2025, "revenue": 180.0, "ebit": 36.0, "net_income": 18.0},
    ],
    "normalization": {
        "method": "avg_margin",             # avg_margin|avg_earnings|latest|direct
        "window": None,
        "current_revenue": None,
        "one_off_adjustments": [],           # [{"item": "...", "amount": +12.3}] 正=加回
        "tax_rate": 0.25,
        "da": 10.0,
        "maintenance_capex": None,
        # 股东口径（对账）用：
        "normalized_net_income": None,       # method=direct 时
    },
    "capital_cost": {"wacc": 0.10},        # 或 {"rf":..,"erp":..,"beta":..,"kd_pretax":..,"tax":..,"we":..} → 五件套
    "bridge": {"netcash": 30.0, "minority": 0.0, "shares": 10.0, "price": 25.0},
    "g": 0.02,                              # 历史增长情景；标准默认 g=0
    "cost_grid": [0.07, 0.08, 0.09, 0.10, 0.11, 0.12, 0.13, 0.15],
    "margin_grid": [0.8, 0.9, 1.0, 1.1, 1.2],
}


from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import valuation_policy


def _num(x, default=None):
    if x is None:
        return default
    return float(x)


# ---------------- 股东口径 ----------------
def step1_equity(P):
    """① 跨周期归母净利率 → 正常化归母净利润（未调一次性）"""
    norm = dict(P.get("normalization") or {})
    method = str(norm.get("method", "avg_net_margin"))
    if method == "avg_margin":          # 兼容企业口径输入文件
        method = "avg_net_margin"
    hist = list(P.get("history") or [])
    out = {"method": method}
    if method == "direct":
        ni = _num(norm.get("normalized_net_income"))
        if ni is None:
            raise ValueError("method=direct 需 normalization.normalized_net_income")
        out.update({"ni": ni, "note": "直接给定（①由外部完成）"})
        return out
    if not hist:
        raise ValueError("需 history（或 method=direct）")
    w = int(norm.get("window") or len(hist))
    hw = hist[-w:]
    years = [h.get("year") for h in hw]
    out["window"] = [years[0], years[-1]] if years and years[0] is not None else f"近{len(hw)}年"
    if method == "avg_net_income":
        ni = sum(_num(h["net_income"]) for h in hw) / len(hw)
        out.update({"ni": ni, "avg_ni": ni})
        return out
    if method == "latest":
        ni = _num(hw[-1]["net_income"])
        out.update({"ni": ni, "note": "取窗口末年"})
        return out
    margins = [_num(h["net_income"]) / _num(h["revenue"]) for h in hw]
    avg_m = sum(margins) / len(margins)
    cur_rev = _num(norm.get("current_revenue"))
    if cur_rev is None:
        cur_rev = _num(hw[-1]["revenue"])
    out.update({"margins": margins, "avg_margin": avg_m,
                "current_revenue": cur_rev, "ni": avg_m * cur_rev})
    return out


def ke_of(P):
    cc = dict(P.get("capital_cost") or {})
    if cc.get("ke") is not None:
        return _num(cc["ke"]), {"source": "直接给定"}
    rf, erp, beta = _num(cc["rf"]), _num(cc["erp"]), _num(cc["beta"])
    ke = rf + beta * erp
    return ke, {"source": "五件套合成 Ke=Rf+β×ERP", "rf": rf, "erp": erp, "beta": beta}


def epv_equity(NI, ke, g, nc, sh):
    """给定 NI、Ke、g → 经营价值/股权价值/每股（＋净现金）；Ke−g≤0 返回 None"""
    den = ke - g
    if den <= 1e-12:
        return None
    op = NI * (1.0 + g) / den
    eq = op + nc
    return {"operating": op, "equity": eq, "per": eq / sh}


def compute_equity(P):
    valuation_policy.capital_cost(P, P.get('capital_cost') or {}, mode='equity')
    S1 = step1_equity(P)
    norm = dict(P.get("normalization") or {})
    one_items = [{"item": str(o.get("item", "")), "amount": _num(o.get("amount"), 0.0)}
                 for o in (norm.get("one_off_adjustments") or [])]
    one_sum = sum(o["amount"] for o in one_items)
    NI = S1["ni"] + one_sum
    ke, ked = ke_of(P)
    br = dict(P.get("bridge") or {})
    nc = _num(br.get("netcash"), 0.0)
    sh = _num(br.get("shares"))
    if not sh:
        raise ValueError("bridge.shares 必填且 >0")
    price = _num(br.get("price"))
    g = valuation_policy.growth(P, default=0.0)
    main = epv_equity(NI, ke, g, nc, sh)
    R = {"meta": {k: P.get(k) for k in ("company", "currency", "anchor")},
         "caliber": "equity",
         "steps": {"s1": S1, "one_off": one_items, "one_off_sum": one_sum, "NI": NI},
         "ke": {"value": ke, "detail": ked},
         "bridge": {"netcash": nc, "shares": sh, "price": price},
         "g": g, "epv": main}
    costs = sorted(set(float(x) for x in (P.get("cost_grid") or [])) | {ke})
    R["grid_ke"] = {
        "costs": costs,
        "per": [None if epv_equity(NI, c, g, nc, sh) is None else epv_equity(NI, c, g, nc, sh)["per"]
                for c in costs],
    }
    mgrid = [float(x) for x in (P.get("margin_grid") or [])]
    R["grid_margin"] = {
        "factors": mgrid,
        "per": [None if epv_equity(NI * f, ke, g, nc, sh) is None else epv_equity(NI * f, ke, g, nc, sh)["per"]
                for f in mgrid],
    }
    if price is not None:
        base = NI * (1.0 + g)
        den_t = price * sh - nc
        implied_cap = (base / den_t) if den_t > 0 else None
        R["reverse"] = {
            "price": price,
            "per_main": main["per"] if main else None,
            "gap": (price - main["per"]) if main else None,
            "implied_cap_rate": implied_cap,
            "implied_ke": (g + implied_cap) if implied_cap is not None else None,
        }
    else:
        R["reverse"] = None
    return R


# ---------------- 企业口径（对账备选） ----------------
def step1_enterprise(P):
    norm = dict(P.get("normalization") or {})
    method = str(norm.get("method_enterprise", norm.get("method", "avg_margin")))
    if method.startswith("avg_net"):
        method = "avg_margin"
    hist = list(P.get("history") or [])
    out = {"method": method}
    if method == "direct":
        e = _num(norm.get("normalized_ebit"))
        if e is None:
            raise ValueError("enterprise/direct 需 normalization.normalized_ebit")
        out.update({"norm_ebit": e, "note": "直接给定"})
        return out
    if not hist:
        raise ValueError("需 history")
    w = int(norm.get("window") or len(hist))
    hw = hist[-w:]
    years = [h.get("year") for h in hw]
    out["window"] = [years[0], years[-1]] if years and years[0] is not None else f"近{len(hw)}年"
    if method == "avg_earnings":
        e = sum(_num(h["ebit"]) for h in hw) / len(hw)
        out.update({"norm_ebit": e})
        return out
    if method == "latest":
        e = _num(hw[-1]["ebit"])
        out.update({"norm_ebit": e})
        return out
    margins = [_num(h["ebit"]) / _num(h["revenue"]) for h in hw]
    avg_m = sum(margins) / len(margins)
    cur_rev = _num(norm.get("current_revenue"))
    if cur_rev is None:
        cur_rev = _num(hw[-1]["revenue"])
    out.update({"margins": margins, "avg_margin": avg_m, "current_revenue": cur_rev,
                "norm_ebit": avg_m * cur_rev})
    return out


def wacc_of(P):
    cc = dict(P.get("capital_cost") or {})
    if cc.get("wacc") is not None:
        return _num(cc["wacc"]), {"source": "直接给定"}
    rf, erp, beta = _num(cc["rf"]), _num(cc["erp"]), _num(cc["beta"])
    kd_pre, tax = _num(cc["kd_pretax"]), _num(cc.get("tax"))
    we = _num(cc["we"])
    wd = _num(cc.get("wd"))
    if wd is None:
        wd = 1.0 - we
    ke = rf + beta * erp
    kd = kd_pre * (1.0 - tax)
    wacc = we * ke + wd * kd
    return wacc, {"source": "五件套合成", "ke": ke, "kd_after": kd, "we": we, "wd": wd}


def compute_enterprise(P):
    valuation_policy.capital_cost(P, P.get('capital_cost') or {}, mode='enterprise')
    S1 = step1_enterprise(P)
    norm = dict(P.get("normalization") or {})
    one_items = [{"item": str(o.get("item", "")), "amount": _num(o.get("amount"), 0.0)}
                 for o in (norm.get("one_off_adjustments") or [])]
    one_sum = sum(o["amount"] for o in one_items)
    ebit_adj = S1["norm_ebit"] + one_sum
    tax = valuation_policy.tax_rate(norm)
    nopat = ebit_adj * (1.0 - tax)
    da = _num(norm.get("da"), 0.0)
    mc = _num(norm.get("maintenance_capex"))
    mc_approx = mc is None
    if mc is None:
        mc = da
    C = nopat + da - mc
    w, wd = wacc_of(P)
    br = dict(P.get("bridge") or {})
    nc = _num(br.get("netcash"), 0.0)
    mi = _num(br.get("minority"), 0.0)
    sh = _num(br.get("shares"))
    if not sh:
        raise ValueError("bridge.shares 必填且 >0")
    price = _num(br.get("price"))
    g = valuation_policy.growth(P, default=0.0)

    def at_c(C_, w_, g_):
        den = w_ - g_
        if den <= 1e-12:
            return None
        ev = C_ * (1.0 + g_) / den
        eq = ev + nc - mi
        return {"ev": ev, "equity": eq, "per": eq / sh}

    def at(w_, g_):
        return at_c(C, w_, g_)

    R = {"meta": {k: P.get(k) for k in ("company", "currency", "anchor")},
         "caliber": "enterprise",
         "steps": {"s1": S1, "one_off": one_items, "s2_ebit_adj": ebit_adj,
                   "tax_rate": tax, "s3_nopat": nopat, "s4_da": da,
                   "s5_maintenance_capex": mc, "s5_approx": mc_approx, "C": C},
         "wacc": {"value": w, "detail": wd},
         "bridge": {"netcash": nc, "minority": mi, "shares": sh, "price": price},
         "g": g, "epv": at(w, g)}
    costs = sorted(set(float(x) for x in (P.get("cost_grid") or [])) | {w})
    R["grid_ke"] = {"costs": costs,
                    "per": [None if at(c, g) is None else at(c, g)["per"] for c in costs]}
    mgrid = [float(x) for x in (P.get("margin_grid") or [])]
    R["grid_margin"] = {"factors": mgrid,
                        "per": [None if at_c(C * f, w, g) is None else at_c(C * f, w, g)["per"] for f in mgrid]}
    R["reverse"] = None
    if price is not None:
        eq_t = price * sh
        ev_t = eq_t - nc + mi
        main = at(w, g)
        per0 = main["per"] if main else None
        base = C * (1.0 + g)
        R["reverse"] = {"price": price, "gap": price - per0 if per0 is not None else None,
                        "implied_cap_rate": (base / ev_t) if ev_t > 0 else None,
                        "implied_ke": None}
    return R


def compute_all(P):
    caliber = str(P.get("caliber", "enterprise"))
    if caliber == "equity":
        return compute_equity(P)
    return compute_enterprise(P)


# ---------------- 报告 ----------------
def report(P, R):
    cur = P.get("currency", "元")
    print("=" * 78)
    label = '标准 EPV（零增长）' if R['g'] == 0 else f"增长调整盈利价值（g={R['g']:.2%}）"
    print(f"{label} · {P.get('company', '?')}")
    print(f"口径：{P.get('anchor', '')}｜货币：{cur}｜口径模式：{R['caliber']}")
    if R["caliber"] == "equity":
        st = R["steps"]
        s1 = st["s1"]
        g = R["g"]
        print("\n[正常化]（股东口径）")
        if s1["method"] == "avg_net_margin":
            ms = "／".join(f"{m:.2%}" for m in s1["margins"])
            print(f"  ① 跨周期归母净利率：窗口 {s1['window']}；各年 {ms}；均值 {s1['avg_margin']:.4%} × 当期收入 {s1['current_revenue']:,.2f} = {s1['ni']:,.4f}")
        elif s1["method"] == "avg_net_income":
            print(f"  ① 跨周期：窗口 {s1['window']} 平均归母净利 = {s1['ni']:,.4f}")
        elif s1["method"] == "latest":
            print(f"  ① 正常化归母净利（末年）= {s1['ni']:,.4f}")
        else:
            print(f"  ① 直接给定归母净利 = {s1['ni']:,.4f}")
        if st["one_off"]:
            items = "；".join(f"{o['item']} {o['amount']:+,.2f}" for o in st["one_off"])
            print(f"  ② 一次性调整：{items}")
        else:
            print("  ② 一次性调整：无")
        print(f"  = 正常化归母净利润 NI = {st['NI']:,.4f}")
        ke = R["ke"]
        print(f"\n[资本成本] Ke = {ke['value']:.4%}（{ke['detail']['source']}）")
        br = R["bridge"]
        print(f"[桥接] ＋净现金 {br['netcash']:,.2f}｜股本 {br['shares']:,.2f}（不扣少数股东）")
        v = R["epv"]
        print(f"\n[EPV（＋净现金；g={g:.0%}）] 经营价值 {v['operating']:,.2f}／股权价值 {v['equity']:,.2f}／每股 {v['per']:,.4f}")
        print(f"\n[敏感性：Ke]（每股；g={g:.0%}）")
        for c, per_ in zip(R["grid_ke"]["costs"], R["grid_ke"]["per"]):
            tag = " *" if abs(c - ke["value"]) < 1e-9 else ""
            print(f"  {c:>7.2%}{tag} → {per_:,.2f}" if per_ is not None else f"  {c:>7.2%}{tag} → inf")
        if R["grid_margin"]["factors"]:
            print(f"\n[敏感性：正常化净利率档]（每股；g={g:.0%}；档位=相对 NI 倍率）")
            for f_, per_ in zip(R["grid_margin"]["factors"], R["grid_margin"]["per"]):
                tag = " *" if abs(f_ - 1.0) < 1e-9 else ""
                print(f"  {f_:>5.2f}{tag} → {per_:,.2f}" if per_ is not None else f"  {f_:>5.2f}{tag} → inf")
        if R["reverse"]:
            rv = R["reverse"]
            print("\n[反推读数]")
            print(f"  市价 {rv['price']:,.4f}：市价 − 主口径每股 = {rv['gap']:+,.4f} {cur}/股")
            if rv["implied_cap_rate"] is not None:
                print(f"  现价隐含资本化率 = {rv['implied_cap_rate']:.4%}（＝NI×(1+g)÷（市值−净现金））")
                print(f"  现价隐含要求回报 Ke = {rv['implied_ke']:.4%}（＝该值＋g）")
    else:
        st = R["steps"]
        s1 = st["s1"]
        g = R["g"]
        print("\n[五道工序]（企业口径）")
        if s1["method"] == "avg_margin":
            ms = "／".join(f"{m:.2%}" for m in s1["margins"])
            print(f"  ① 跨周期经营利润率：窗口 {s1['window']}；各年 {ms}；均值 {s1['avg_margin']:.4%} × 当期收入 {s1['current_revenue']:,.2f} = {s1['norm_ebit']:,.4f}")
        elif s1["method"] == "avg_earnings":
            print(f"  ① 跨周期：窗口 {s1['window']} 平均经营利润 = {s1['norm_ebit']:,.4f}")
        elif s1["method"] == "latest":
            print(f"  ① 正常化经营利润（末年调整）= {s1['norm_ebit']:,.4f}")
        else:
            print(f"  ① 直接给定正常化经营利润 = {s1['norm_ebit']:,.4f}")
        if st["one_off"]:
            items = "；".join(f"{o['item']} {o['amount']:+,.2f}" for o in st["one_off"])
            print(f"  ② 一次性调整：{items}（合计 {sum(o['amount'] for o in st['one_off']):+,.4f}）")
        else:
            print("  ② 一次性调整：无")
        print(f"  → 调整后经营利润 = {st['s2_ebit_adj']:,.4f}")
        print(f"  ③ 税后化：×(1−{st['tax_rate']:.2%}) = {st['s3_nopat']:,.4f}")
        print(f"  ④ 折旧修正：+ {st['s4_da']:,.2f}")
        print(f"  ⑤ 维护性资本开支：− {st['s5_maintenance_capex']:,.2f}" + ("（缺省＝D&A 近似，假设级）" if st["s5_approx"] else ""))
        print(f"  = 可持续盈利 C = {st['C']:,.4f}")
        w = R["wacc"]
        print(f"\n[资本成本] WACC = {w['value']:.4%}（{w['detail']['source']}）")
        if w["detail"].get("ke") is not None:
            print(f"    Ke = {w['detail']['ke']:.4%}｜Kd税后 = {w['detail']['kd_after']:.4%}｜权重 E {w['detail']['we']:.4%} / D {w['detail']['wd']:.4%}")
        br = R["bridge"]
        print(f"[桥接] ＋净现金 {br['netcash']:,.2f}｜−少数股东权益 {br['minority']:,.2f}｜股本 {br['shares']:,.2f}")
        v = R["epv"]
        if v is not None:
            print(f"\n[EPV（＋净现金−少数股东；g={g:.0%}）] 经营价值 {v['ev']:,.2f}／股权价值 {v['equity']:,.2f}／每股 {v['per']:,.4f}")
        else:
            print("\n[EPV] 无解（WACC−g≤0）")
        print(f"\n[敏感性：WACC]（每股；g={g:.0%}）")
        for c, per_ in zip(R["grid_ke"]["costs"], R["grid_ke"]["per"]):
            tag = " *" if abs(c - w["value"]) < 1e-9 else ""
            print(f"  {c:>7.2%}{tag} → {per_:,.2f}" if per_ is not None else f"  {c:>7.2%}{tag} → inf")
        if R["grid_margin"]["factors"]:
            print(f"\n[敏感性：正常化经营利润率档]（每股；g={g:.0%}；档位=相对 C 倍率）")
            for f_, per_ in zip(R["grid_margin"]["factors"], R["grid_margin"]["per"]):
                tag = " *" if abs(f_ - 1.0) < 1e-9 else ""
                print(f"  {f_:>5.2f}{tag} → {per_:,.2f}" if per_ is not None else f"  {f_:>5.2f}{tag} → inf")
        if R["reverse"]:
            rv = R["reverse"]
            print("\n[反推读数]")
            print(f"  市价 {rv['price']:,.4f}：市价 − 主口径每股 = {rv['gap']:+,.4f} {cur}/股")
            if rv["implied_cap_rate"] is not None:
                print(f"  现价隐含资本化率 = {rv['implied_cap_rate']:.4%}（＝C×(1+g)÷（市值−净现金＋少数股东权益））")
    print("\n模型演算，非预测，不构成投资建议。")


# ---------------- 自检 ----------------
def selftest():
    """公式级验收：内置算例 vs Fraction 精确复算"""
    ok = True
    # ① 企业口径（主口径）：EBIT=20，t=25%，D&A=10、维护=8 → C=17；WACC=10%，现金30，股本10
    Cv = Fraction(20) * Fraction(3, 4) + 10 - 8          # 17
    per2b = (Cv * Fraction(102, 100) / Fraction(8, 100) + 30) / 10   # 24.675
    P = {"caliber": "enterprise",
         "history": [{"year": 2025, "revenue": 100, "ebit": 20}],
         "normalization": {"tax_rate": 0.25, "da": 10, "maintenance_capex": 8},
         "capital_cost": {"wacc": 0.10},
         "bridge": {"netcash": 30, "minority": 0, "shares": 10, "price": 25},
         "g": 0.02, "cost_grid": [0.10], "margin_grid": [0.5]}
    P.update(company_type='non_financial', cashflow_currency='CNY', g_source='synthetic growth scenario')
    P['normalization']['tax_source'] = 'synthetic company tax'
    P['capital_cost'].update(currency='CNY', source='synthetic WACC')
    R = compute_all(P)
    checks = [
        ("企业口径①正常化 EBIT", R["steps"]["s1"]["norm_ebit"], Fraction(20)),
        ("企业口径 C", R["steps"]["C"], Cv),
        ("企业口径 每股（g=2%）", R["epv"]["per"], per2b),
        # 反推：隐含资本化率 = 17×1.02 ÷ (25×10 − 30 + 0) = 17.34/220
        ("反推隐含资本化率（企业）", R["reverse"]["implied_cap_rate"], Cv * Fraction(102, 100) / 220),
    ]
    for name, got, exp in checks:
        good = got is not None and abs(float(got) - float(exp)) < 1e-9
        ok = ok and good
        print(f"  [{'OK' if good else 'FAIL'}] {name}: got={float(got) if got is not None else None:.10f} exp={float(exp):.10f}")
    # 显式增长率必须传入实际公式，不能静默改回历史 2%。
    P3 = dict(P); P3["g"] = 0.05
    R3 = compute_all(P3)
    good = abs(R3["g"] - 0.05) < 1e-12 and abs(R3['epv']['per'] - 38.7) < 1e-9
    ok = ok and good
    print(f"  [{'OK' if good else 'FAIL'}] 显式 g=5%：每股 38.7: {R3['epv']['per']}")
    # 股东口径回归（对账路径仍可用）
    P2 = {"caliber": "equity",
          "history": [{"year": 2025, "revenue": 180, "net_income": 18}],
          "normalization": {"method": "avg_net_margin"},
          "capital_cost": {"ke": 0.10},
          "bridge": {"netcash": 20, "shares": 10, "price": 25},
          "g": 0.02, "cost_grid": [0.10], "margin_grid": [0.5]}
    P2.update(company_type='non_financial', cashflow_currency='CNY', g_source='synthetic growth scenario')
    P2['capital_cost'].update(currency='CNY', source='synthetic Ke')
    R2 = compute_all(P2)
    ni = Fraction(18)
    per2e = (ni * Fraction(102, 100) / Fraction(8, 100) + 20) / 10   # 24.95
    for name, got, exp in [("股东口径①正常化 NI", R2["steps"]["NI"], ni),
                           ("股东口径 每股（g=2%）", R2["epv"]["per"], per2e)]:
        good = abs(float(got) - float(exp)) < 1e-9
        ok = ok and good
        print(f"  [{'OK' if good else 'FAIL'}] {name}: got={float(got):.10f} exp={float(exp):.10f}")
    # 边界：r=g → None
    edge = epv_equity(18.0, 0.02, 0.02, 20, 10)
    good = edge is None
    ok = ok and good
    print(f"  [{'OK' if good else 'FAIL'}] 边界 r=g → None: {edge}")
    print("\nselftest " + ("通过 ✓" if ok else "失败 ✗"))
    return 0 if ok else 1


# ---------------- 主程序 ----------------
def main():
    ap = argparse.ArgumentParser(description="EPV 计算器（标准 g=0；非零 g 为显式增长情景）")
    ap.add_argument("--data", help="完整输入 JSON；不从历史示例补参数")
    ap.add_argument("--out", help="结构化数字包输出路径（JSON）")
    ap.add_argument("--caliber", choices=["equity", "enterprise"], help="覆盖口径模式")
    ap.add_argument("--selftest", action="store_true", help="Fraction 精确对拍自检")
    args = ap.parse_args()
    if args.selftest:
        raise SystemExit(selftest())
    if not args.data:
        ap.error('实际估值必须提供 --data；公式验证请用 --selftest')
    with open(args.data, encoding="utf-8") as f:
        P = json.load(f)
    if args.caliber:
        P["caliber"] = args.caliber
    R = compute_all(P)
    report(P, R)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(R, f, ensure_ascii=False, indent=2)
        print(f"\n数字包已写入: {args.out}")


if __name__ == "__main__":
    main()
