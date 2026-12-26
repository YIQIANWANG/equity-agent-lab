#!/usr/bin/env python3
"""两阶段 FCFF 标准 DCF 计算器（配 references/standard-dcf-workflow.md）。

核心纪律：全部数字脚本计算禁手算；敏感性网格/三情景/反推必须由本模块同一
函数生成。直接运行本文件 = 腾讯 2026-09 基准案例（预测表 + 桥接 + 网格 + 现价反推）。

用法：
    python3 dcf_two_stage.py                  # 跑腾讯基准案例
    from dcf_two_stage import dcf, grid, solve_implied
"""


def dcf(g_rev, ebitda_m, da_pct, capex_abs, capex_pct, wacc, g_term, rev0,
        tax=0.18, net_cash=0.0, inv_assets=0.0, haircut=0.30,
        shares=1.0, fx=1.0, base_year=None):
    """两阶段 FCFF 估值。所有金额用同一单位（如「亿元」）。

    - g_rev / ebitda_m / da_pct：长度 N 的列表（N=显性预测年数）
    - capex_abs：长度 N；某年用收入百分比时填 None 并配 capex_pct 同位置的值
    - capex_pct：长度 N；仅 capex_abs[i] is None 时生效（收入占比）
    - rev0：预测期前一年收入基数
    - shares / fx：股本（与金额同币种）；fx = 本币→目标币乘数
      （如 人民币→港元 用 1/0.8545≈1.1703）
    返回 dict：ev / pv_fcff / pv_tv / tv / equity / ps（目标币每股）/ rows
    """
    n = len(g_rev)
    rev = []
    r = rev0
    for gi in g_rev:
        r *= (1 + gi)
        rev.append(r)

    rows = []
    pv_fcff = 0.0
    last_fcff = 0.0
    for i in range(n):
        capex = capex_abs[i] if capex_abs[i] is not None else rev[i] * capex_pct[i]
        ebitda = rev[i] * ebitda_m[i]
        da = rev[i] * da_pct[i]
        ebit = ebitda - da
        fcff = ebit * (1 - tax) + da - capex          # ΔNWC 默认中性
        pv = fcff / (1 + wacc) ** (i + 1)
        pv_fcff += pv
        last_fcff = fcff
        rows.append({
            "year": (base_year + i) if base_year else i + 1,
            "rev": rev[i], "ebitda": ebitda, "ebit": ebit, "ebit_m": ebit / rev[i],
            "da": da, "capex": capex, "fcff": fcff, "pv": pv,
        })
    tv = last_fcff * (1 + g_term) / (wacc - g_term)
    pv_tv = tv / (1 + wacc) ** n
    ev = pv_fcff + pv_tv
    equity = ev + net_cash + inv_assets * (1 - haircut)
    ps = equity / shares * fx
    return {
        "ev": ev, "pv_fcff": pv_fcff, "pv_tv": pv_tv, "tv": tv, "last_fcff": last_fcff,
        "equity": equity, "ps": ps, "rows": rows,
    }


def grid(kwargs, waccs, gs):
    """敏感性网格 {(wacc, g): 每股}。禁手填——出表直接遍历本函数。"""
    return {(w, g): dcf(**{**kwargs, 'wacc': w, 'g_term': g})['ps']
            for w in waccs for g in gs}


def solve_implied(kwargs, target_ps, param, lo, hi, iters=100):
    """二分求使 ps == target 的 param（'wacc' 或 'g_term'）。

    先自动判别单调方向（价值随 wacc 递减、随 g 递增）——方向写反会「收敛」到
    搜索边界值（历史事故：隐含 g 被反推成边界 8%）。判别 + 区间断言，防再犯。
    """
    def f(x):
        return dcf(**{**kwargs, param: x})['ps']

    flo, fhi = f(lo), f(hi)
    decreasing = flo > fhi
    if (flo - target_ps) * (fhi - target_ps) > 0:
        raise ValueError(f'目标值不在 lo/hi 覆盖的价值区间内：{float(min(flo, fhi)):.1f} ~ '
                         f'{float(max(flo, fhi)):.1f} vs {float(target_ps):.1f}')
    for _ in range(iters):
        mid = (lo + hi) / 2
        fm = f(mid)
        if (fm > target_ps) == decreasing:   # mid 处价值偏高 → 参数取值偏低 → 抬高下界
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


# ----------------------- 腾讯 2026-09 基准案例（校准用） -----------------------
TENCENT = {
    "g_rev": [0.11, 0.09, 0.08, 0.07, 0.065, 0.06, 0.055, 0.05, 0.045, 0.04],
    "ebitda_m": [0.395, 0.400, 0.405, 0.410, 0.410, 0.410, 0.410, 0.410, 0.410, 0.410],
    "da_pct": [0.058, 0.077, 0.092, 0.105, 0.112, 0.114, 0.115, 0.115, 0.115, 0.115],
    "capex_abs": [1900, 2100, 1600, 1500, 1500, None, None, None, None, None],
    "capex_pct": [None] * 5 + [0.120, 0.115, 0.110, 0.110, 0.110],
    "rev0": 7517.7, "tax": 0.18, "net_cash": 582.0, "inv_assets": 8751.0, "haircut": 0.30,
    "shares": 90.95, "fx": 1 / 0.8545, "base_year": 2026,
}
TENCENT_WACC = 0.103
TENCENT_G = 0.030
TENCENT_PRICE = 426.0


def _main():
    base = {**TENCENT, 'wacc': TENCENT_WACC, 'g_term': TENCENT_G}
    res = dcf(**base)
    print('=== 预测表（人民币亿元）===')
    print(f"{'年':<6}{'收入':>9}{'EBITDA':>9}{'EBIT':>9}{'EBIT%':>7}"
          f"{'D&A':>8}{'CapEx':>8}{'FCFF':>9}{'PV':>9}")
    for x in res['rows']:
        print(f"{x['year']:<6}{x['rev']:>9,.0f}{x['ebitda']:>9,.0f}{x['ebit']:>9,.0f}"
              f"{x['ebit_m']:>7.1%}{x['da']:>8,.0f}{x['capex']:>8,.0f}"
              f"{x['fcff']:>9,.0f}{x['pv']:>9,.0f}")
    print(f"\nPV(FCFF)={res['pv_fcff']:,.0f}  TV={res['tv']:,.0f}  "
          f"PV(TV)={res['pv_tv']:,.0f}（占EV {res['pv_tv'] / res['ev']:.1%}）")
    print(f"EV={res['ev']:,.0f} + 净现金 {TENCENT['net_cash']:,.0f} + 投资组合(7折) "
          f"{TENCENT['inv_assets'] * 0.7:,.0f} = 股权 {res['equity']:,.0f}")
    print(f"每股 {res['equity'] / TENCENT['shares']:.1f} 元 = {res['ps']:.1f} 港元"
          f"（现价 {TENCENT_PRICE}，{res['ps'] / TENCENT_PRICE - 1:+.1%}）")

    print('\n=== 敏感性 WACC×g（每股港元）===')
    ws = [0.090, 0.095, 0.100, 0.105, 0.110, 0.115]
    gs = [0.020, 0.025, 0.030, 0.035, 0.040]
    gd = grid(base, ws, gs)
    print('WACC\\g ' + ''.join(f'{g:>9.1%}' for g in gs))
    for w in ws:
        print(f'{w:>6.1%} ' + ''.join(f'{gd[(w, g)]:>9.0f}' for g in gs))

    print('\n=== 现价反推 ===')
    w_impl = solve_implied(base, TENCENT_PRICE, 'wacc', 0.08, 0.16)
    g_impl = solve_implied(base, TENCENT_PRICE, 'g_term', -0.02, 0.06)
    print(f'隐含 WACC（g=3.0% 固定）: {w_impl:.2%}')
    print(f'隐含 g（WACC=10.3% 固定）: {g_impl:.2%}')


if __name__ == '__main__':
    _main()
