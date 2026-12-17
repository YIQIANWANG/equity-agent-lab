#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""三引擎适用性前置检查（出深度卡前强制跑）。

回答一个问题：这个标的能不能承受 ②EPV / ③DCF 的企业口径定价？
不能的（典型：高杠杆 + 深度折价 + 负自由现金流的烟蒂股），只出①穿透回报卡。

四项判据（全部来自事实包，不需要先跑三引擎）：
  P1 穿透可定价：已核现金结余 ≤ 0  → ①无正门槛价
  P2 资本成本可行：WACC − g < 2 个百分点 → EPV 分母过窄、倍数放大
  P3 DCF 可行：FCFF 基期 ≤ 0 → 显性期与终值全为负
  P4 桥接可行：净债务 > 整体市值 → 净债务+少数股东权益大概率吃掉全部企业价值

裁决：
  penetration_only  有致命项（P3，或 P1，或 P2∧P4）
  conditional       命中 P2 或 P4 之一，可出卡但必须在卡面/底稿标注
  full              四项全不命中，三引擎照常

用法：
  python3 -B scripts/precheck.py --facts <facts.json>
  python3 -B scripts/precheck.py --facts <facts.json> --json
退出码：0 = full/conditional（可继续），3 = penetration_only（不要出三引擎卡）。
"""
from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import valuation_policy

WACC_SPREAD_MIN = Decimal("0.02")  # WACC−g 下限：低于 2 个百分点即视为分母过窄
NETDEBT_TO_MCAP = Decimal("1")    # 净债务 / 整体市值 阈值


def dec(value, name):
    if isinstance(value, bool):
        raise ValueError(f"{name} 不能为布尔值")
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError):
        raise ValueError(f"{name} 不是有效数值: {value!r}")


def need(mapping, key, where):
    if not isinstance(mapping, dict) or key not in mapping:
        raise ValueError(f"{where} 缺少字段 {key}")
    return mapping[key]


def evaluate(facts):
    valuation_policy.non_financial(facts)
    quote = need(facts, "quote", "pack")
    mcap = dec(need(quote, "market_cap", "quote"), "quote.market_cap")
    price = dec(need(quote, "price", "quote"), "quote.price")
    bridge = need(facts, "bridge", "pack")
    netcash = dec(need(bridge, "netcash", "bridge"), "bridge.netcash")
    minority = dec(need(bridge, "minority", "bridge"), "bridge.minority")
    wacc_in = need(facts, "wacc", "pack")
    rf = dec(need(wacc_in, "rf", "wacc"), "wacc.rf")
    erp = dec(need(wacc_in, "erp", "wacc"), "wacc.erp")
    beta = dec(need(wacc_in, "beta", "wacc"), "wacc.beta")
    kd = dec(need(wacc_in, "kd_pretax", "wacc"), "wacc.kd_pretax")
    tax = dec(need(wacc_in, "tax_effective", "wacc"), "wacc.tax_effective")
    we = dec(need(wacc_in, "we", "wacc"), "wacc.we")
    wd = dec(need(wacc_in, "wd", "wacc"), "wacc.wd")
    dcf = need(facts, "dcf", "pack")
    fcff0 = dec(need(dcf, "fcff0", "dcf"), "dcf.fcff0")
    g = dec(need(dcf, "g", "dcf"), "dcf.g")
    epv_g = Decimal(str(valuation_policy.growth(facts.get("epv") or {}, default=0.0)))

    ke = rf + beta * erp
    kd_after = kd * (Decimal("1") - tax)
    wacc = ke * we + kd_after * wd
    spread = min(wacc - g, wacc - epv_g)

    checks = []

    # P1 穿透可定价（可选：事实包带已核现金结余时才判）
    pen_cash = None
    pen = facts.get("penetration")
    if isinstance(pen, dict):
        cash_base = pen.get("cash_base")
        if isinstance(cash_base, dict) and cash_base.get("amount") is not None:
            pen_cash = dec(cash_base["amount"], "penetration.cash_base.amount")
        elif isinstance(pen.get("cash_years"), list) and pen["cash_years"]:
            pen_cash = None  # 逐年桥未汇总，留到①引擎出数后复核
    checks.append({
        "id": "P1",
        "name": "穿透可定价",
        "hit": (pen_cash is not None and pen_cash <= 0),
        "detail": ("现金结余 %s ≤ 0，①无正门槛价" % pen_cash) if (pen_cash is not None and pen_cash <= 0)
        else ("现金结余 %s > 0" % pen_cash) if pen_cash is not None
        else "未提供已核现金结余，留待①引擎出数后复核",
        "value": None if pen_cash is None else str(pen_cash),
    })

    # P2 资本成本可行
    p2 = spread < WACC_SPREAD_MIN
    checks.append({
        "id": "P2",
        "name": "资本成本可行",
        "hit": p2,
        "detail": f"WACC {wacc:.4%}；DCF g {g:.2%}／EPV g {epv_g:.2%}；最小利差 {spread:.4%}"
                  + ("（分母过窄，倍数放大）" if p2 else "（正常）"),
        "value": str(wacc),
    })

    # P3 DCF 可行
    p3 = fcff0 <= 0
    checks.append({
        "id": "P3",
        "name": "DCF 可行",
        "hit": p3,
        "detail": f"FCFF 基期 {fcff0} 亿元" + ("（≤0，显性期与终值全为负）" if p3 else "（>0）"),
        "value": str(fcff0),
    })

    # P4 桥接可行
    ratio = (abs(netcash) / mcap) if mcap > 0 else None
    p4 = netcash < 0 and abs(netcash) > mcap * NETDEBT_TO_MCAP
    if netcash >= 0:
        p4_detail = f"净现金 {netcash} 亿元（无净债务，桥接为正）"
    elif p4:
        p4_detail = (f"净债务 {abs(netcash)} 亿元 = 市值 {mcap} 的 {ratio:.2f} 倍"
                     "（净债务>市值，减完少数股东权益后股权大概率为负）")
    else:
        p4_detail = f"净债务 {abs(netcash)} 亿元 = 市值的 {ratio:.2f} 倍（未超市值）"
    checks.append({
        "id": "P4",
        "name": "桥接可行",
        "hit": p4,
        "detail": p4_detail,
        "value": None if ratio is None else str(ratio),
    })

    p1_hit = checks[0]["hit"]
    if p3 or p1_hit or spread <= 0 or (p2 and p4):
        verdict = "penetration_only"
        reason = ("③DCF 的 FCFF 基期为负" if p3 else
                  "①现金结余非正" if p1_hit else
                  "WACC≤g，无有效永续值" if spread <= 0 else
                  "WACC−g 过窄且净债务超过市值")
    elif p2 or p4:
        verdict = "conditional"
        reason = "资本成本或桥接命中单项，可出卡但须标注口径警示"
    else:
        verdict = "full"
        reason = "四项判据全部通过"

    pb = None
    basics = facts.get("basics")
    if isinstance(basics, dict) and basics.get("pb") is not None:
        pb = dec(basics["pb"], "basics.pb")

    return {
        "company": facts.get("company"),
        "code": facts.get("code"),
        "verdict": verdict,
        "reason": reason,
        "wacc": str(wacc),
        "ke": str(ke),
        "kd_after_tax": str(kd_after),
        "spread_to_g": str(spread),
        "net_debt_to_mcap": None if ratio is None else str(ratio),
        "pb": None if pb is None else str(pb),
        "checks": checks,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--facts", required=True, help="深度卡事实包 JSON")
    ap.add_argument("--json", action="store_true", help="只输出 JSON")
    args = ap.parse_args()

    with open(args.facts) as fh:
        facts = json.load(fh, parse_float=Decimal)
    result = evaluate(facts)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"三引擎适用性前置检查 · {result['company']}（{result['code']}）")
        print(f"WACC {Decimal(result['wacc']):.4%}｜Ke {Decimal(result['ke']):.4%}"
              f"｜Kd税后 {Decimal(result['kd_after_tax']):.4%}"
              f"｜WACC−g {Decimal(result['spread_to_g']):.4%}")
        print()
        for c in result["checks"]:
            print(f"  [{'✗' if c['hit'] else '✓'}] {c['id']} {c['name']}：{c['detail']}")
        print()
        print(f"裁决：{result['verdict']} —— {result['reason']}")
        if result["verdict"] == "penetration_only":
            print("→ 不出三引擎深度卡；改走本技能 scripts/quick_card.py 出①穿透速览卡。")
        elif result["verdict"] == "conditional":
            print("→ 可出卡，但卡面/底稿必须标注命中的口径警示。")
        else:
            print("→ 正常出卡（run_deep_card.py）。")

    return 3 if result["verdict"] == "penetration_only" else 0


if __name__ == "__main__":
    sys.exit(main())
