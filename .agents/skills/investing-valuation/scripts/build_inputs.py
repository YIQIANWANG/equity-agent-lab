#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""事实包 → 三引擎输入 + 共享字段门禁（严格模式）。

- 只做字段映射与一致性断言；不取数、不推断金融数据。
- 共享字段（价格/股本/净现金/少数股东/WACC 五件套）必须逐位一致；
  任何不一致 → GateError，拒绝生成输入（宁可不做卡）。
- ②③ 的 Rf 匹配现金流币种；① 的穿透门槛属于分配策略假设，两种用途不得混淆。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from decimal import Decimal, InvalidOperation
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import valuation_policy

TOL_MCAP_REL = Decimal("0.0001")      # 市值与价格×股本允许 0.01%（防四舍五入）
TOL_BRIDGE_REL = Decimal("0.002")     # 桥接分项与净现金允许 0.2%（分项保留两位小数）
TOL_WEIGHT = Decimal("0.000001")      # E+D 权重合计允许 1e-6


class GateError(ValueError):
    pass


def dec(value, name):
    if isinstance(value, bool):
        raise GateError(f"{name} 不能为布尔值")
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError):
        raise GateError(f"{name} 不是有效数值: {value!r}")


def need(mapping, key, where):
    if not isinstance(mapping, dict) or key not in mapping:
        raise GateError(f"{where} 缺少字段 {key}")
    return mapping[key]


def text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise GateError(f"{name} 必须为非空字符串")
    return value


def build(pack):
    if not isinstance(pack, dict):
        raise GateError("事实包必须是 JSON 对象")
    company = text(need(pack, "company", "pack"), "company")
    code = text(need(pack, "code", "pack"), "code")
    market = text(need(pack, "market", "pack"), "market")
    if market not in {"CN", "HK", "US"}:
        raise GateError("market 必须为 CN/HK/US")
    report_currency = text(need(pack, "report_currency", "pack"), "report_currency")
    valuation_policy.capital_cost(
        {"company_type": pack.get("company_type"), "cashflow_currency": report_currency},
        dict(pack.get("wacc") or {}, tax=(pack.get("wacc") or {}).get("tax_effective")), mode='components')
    quote_currency = text(need(pack, "quote_currency", "pack"), "quote_currency")
    amount_unit = text(need(pack, "amount_unit", "pack"), "amount_unit")
    anchor = need(pack, "anchor", "pack")
    anchor_note = f"价格锚定 {text(need(anchor, 'price_asof', 'anchor'), 'anchor.price_asof')}（深度卡）"

    quote = need(pack, "quote", "pack")
    price = dec(need(quote, "price", "quote"), "quote.price")
    shares = dec(need(quote, "shares", "quote"), "quote.shares")
    mcap = dec(need(quote, "market_cap", "quote"), "quote.market_cap")
    if price <= 0 or shares <= 0 or mcap <= 0:
        raise GateError("价格/股本/市值必须为正")
    if abs(mcap - price * shares) > max(Decimal("0.01"), mcap * TOL_MCAP_REL):
        raise GateError(f"市值与价格×股本不一致：{mcap} vs {price * shares}")

    bridge = need(pack, "bridge", "pack")
    netcash = dec(need(bridge, "netcash", "bridge"), "bridge.netcash")
    minority = dec(need(bridge, "minority", "bridge"), "bridge.minority")
    bshares = dec(need(bridge, "shares", "bridge"), "bridge.shares")
    if bshares != shares:
        raise GateError(f"桥接股本与行情股本不一致：{bshares} vs {shares}")
    comps = [bridge.get(key) for key in ("cash", "trading_assets", "interest_debt")]
    if all(v is not None for v in comps):
        cash, trading, debt = (dec(v, "bridge.component") for v in comps)
        recon = cash + trading - debt
        if abs(recon - netcash) > max(Decimal("0.01"), abs(netcash) * TOL_BRIDGE_REL):
            raise GateError(f"桥接分项合计 {recon} 与净现金 {netcash} 偏差超过 0.2%")

    wacc = need(pack, "wacc", "pack")
    rf = dec(need(wacc, "rf", "wacc"), "wacc.rf")
    erp = dec(need(wacc, "erp", "wacc"), "wacc.erp")
    beta = dec(need(wacc, "beta", "wacc"), "wacc.beta")
    kd_pretax = dec(need(wacc, "kd_pretax", "wacc"), "wacc.kd_pretax")
    tax_effective = dec(need(wacc, "tax_effective", "wacc"), "wacc.tax_effective")
    we = dec(need(wacc, "we", "wacc"), "wacc.we")
    wd = dec(need(wacc, "wd", "wacc"), "wacc.wd")
    if abs(we + wd - Decimal("1")) > TOL_WEIGHT:
        raise GateError(f"市值权重合计不等于 1：{we + wd}")
    if not (Decimal("0") < rf < Decimal("0.2")):
        raise GateError("WACC 的无风险利率超出合理区间（0–20%）")

    dcf = need(pack, "dcf", "pack")
    fcff0 = dec(need(dcf, "fcff0", "dcf"), "dcf.fcff0")
    years = int(need(dcf, "years", "dcf"))
    g_start = dec(need(dcf, "g_start", "dcf"), "dcf.g_start")
    g = dec(need(dcf, "g", "dcf"), "dcf.g")
    valuation_policy.growth(dcf)
    if years < 0 or years > 20:
        raise GateError("显性期年数超出 0–20")

    epv = need(pack, "epv", "pack")
    history = need(epv, "history", "epv")
    if not isinstance(history, list) or len(history) < 5:
        raise GateError("EPV 正常化至少需要 5 个年度")
    normalization = dict(need(epv, "normalization", "epv"))
    tax_normalization = dec(need(pack, "tax_normalization", "pack"), "tax_normalization")
    normalization.setdefault("tax_rate", str(tax_normalization))
    normalization.setdefault("tax_source", pack.get("tax_normalization_source"))
    valuation_policy.tax_rate(normalization)
    if dec(normalization["tax_rate"], "epv.tax_rate") != tax_normalization:
        raise GateError("EPV 正常化税率与事实包 tax_normalization 不一致")

    pen = need(pack, "penetration", "pack")
    pen_rf = need(pen, "rf", "penetration")
    pen_rf_pct = dec(need(pen_rf, "pct", "penetration.rf"), "penetration.rf.pct")
    if not (Decimal("0") < pen_rf_pct < Decimal("20")):
        raise GateError("①门槛 Rf（百分数点）超出合理区间")
    if str(need(pen, "profit", "penetration")["period"]).startswith("FY") is False:
        raise GateError("穿透利润必须使用 FY 财年口径")
    for section in ("profit", "payout", "tax", "buybacks", "quality", "cash_years"):
        if section not in pen:
            raise GateError(f"penetration 缺少 {section}")

    dcf_input = {
        "company": company,
        "company_type": pack["company_type"],
        "cashflow_currency": report_currency,
        "rf_currency": wacc["rf_currency"],
        "rf_source": wacc["rf_source"],
        "erp_source": wacc["erp_source"],
        "tax_source": wacc["tax_source"],
        "currency": report_currency,
        "anchor": anchor_note,
        "fcff0": float(fcff0),
        "netcash": float(netcash),
        "minority": float(minority),
        "shares": float(shares),
        "price": float(price),
        "rf": float(rf),
        "erp": float(erp),
        "beta": float(beta),
        "kd_pretax": float(kd_pretax),
        "tax": float(tax_effective),
        "we": float(we),
        "wd": float(wd),
        "g": float(g),
        "g_source": dcf["g_source"],
        "years": years,
        "g_start": float(g_start),
        "matrix_waccs": [0.07, 0.08, 0.09, 0.10, 0.11, 0.12, 0.13],
        "matrix_gs": [0.0, 0.01, 0.02, 0.03, 0.04, 0.05],
    }

    epv_input = {
        "company": company,
        "company_type": pack["company_type"],
        "cashflow_currency": report_currency,
        "currency": report_currency,
        "anchor": anchor_note,
        "caliber": "enterprise",
        "history": history,
        "normalization": normalization,
        "capital_cost": {
            "rf_currency": wacc["rf_currency"], "rf_source": wacc["rf_source"],
            "erp_source": wacc["erp_source"], "tax_source": wacc["tax_source"],
            "rf": float(rf), "erp": float(erp), "beta": float(beta),
            "kd_pretax": float(kd_pretax), "tax": float(tax_effective),
            "we": float(we), "wd": float(wd),
        },
        "bridge": {
            "netcash": float(netcash), "minority": float(minority),
            "shares": float(shares), "price": float(price),
        },
        "g": valuation_policy.growth(epv, default=0.0),
        "g_source": epv.get("g_source", "标准零增长 EPV"),
        "cost_grid": [0.07, 0.08, 0.09, 0.10, 0.11, 0.12, 0.13, 0.15],
        "margin_grid": [0.8, 0.9, 1.0, 1.1, 1.2],
    }

    pen_input = {
        "name": company,
        "code": code,
        "market": market,
        "report_currency": report_currency,
        "amount_unit": amount_unit,
        "quote": {
            "price": f"{price:.2f}",
            "market_cap": str(mcap),
            "currency": quote_currency,
            "asof": text(need(quote, "asof", "quote"), "quote.asof"),
            "source": text(need(quote, "source", "quote"), "quote.source"),
        },
        "profit": pen["profit"],
        "rf": pen_rf,
        "payout": pen["payout"],
        "tax": pen["tax"],
        "buybacks": pen["buybacks"],
        "quality": pen["quality"],
        "cash_years": pen["cash_years"],
    }
    # 间接法市场的等价现金桥（penetration.cash_base）：11 步收支重建无法落地时的替代入口，
    # 透传给引擎；引擎自身会校验 basis/reconciled/period/reason，本层不重判。
    if pen.get("cash_base") is not None:
        pen_input["cash_base"] = pen["cash_base"]

    checks = []

    def same(field, *values):
        first = values[0]
        if any(v != first for v in values[1:]):
            raise GateError(f"共享字段不一致 [{field}]: {values}")
        checks.append({"field": field, "value": str(first), "status": "ok"})

    same("price", dec(dcf_input["price"], "dcf.price"), dec(epv_input["bridge"]["price"], "epv.price"),
         dec(pen_input["quote"]["price"], "pen.price"))
    same("shares", dec(dcf_input["shares"], "dcf.shares"), dec(epv_input["bridge"]["shares"], "epv.shares"))
    same("netcash", dec(dcf_input["netcash"], "dcf.netcash"), dec(epv_input["bridge"]["netcash"], "epv.netcash"))
    same("minority", dec(dcf_input["minority"], "dcf.minority"), dec(epv_input["bridge"]["minority"], "epv.minority"))
    same("rf_wacc", dec(dcf_input["rf"], "dcf.rf"), dec(epv_input["capital_cost"]["rf"], "epv.rf"))
    same("erp", dec(dcf_input["erp"], "dcf.erp"), dec(epv_input["capital_cost"]["erp"], "epv.erp"))
    same("beta", dec(dcf_input["beta"], "dcf.beta"), dec(epv_input["capital_cost"]["beta"], "epv.beta"))
    same("kd_pretax", dec(dcf_input["kd_pretax"], "dcf.kd"), dec(epv_input["capital_cost"]["kd_pretax"], "epv.kd"))
    same("tax_effective", dec(dcf_input["tax"], "dcf.tax"), dec(epv_input["capital_cost"]["tax"], "epv.tax"))
    same("we", dec(dcf_input["we"], "dcf.we"), dec(epv_input["capital_cost"]["we"], "epv.we"))
    same("wd", dec(dcf_input["wd"], "dcf.wd"), dec(epv_input["capital_cost"]["wd"], "epv.wd"))

    gate = {
        "anchor": {"price_asof": anchor["price_asof"], "report_cutoff": anchor["report_cutoff"]},
        "checks": checks,
        "rf_dual_track": {
            "penetration_hurdle_rf_pct": str(pen_rf_pct),
            "penetration_rf_source": pen_rf.get("source", ""),
            "wacc_rf": str(rf),
            "note": "①门槛属于分配策略假设；②③WACC 的 Rf 必须匹配现金流币种，两者不互相替代。",
        },
        "market_cap": {"used": str(mcap), "price_times_shares": f"{price * shares:.2f}"},
    }
    return {"dcf": dcf_input, "epv": epv_input, "pen": pen_input, "gate": gate}


def write_outputs(result, outdir):
    outdir = pathlib.Path(outdir).expanduser().resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    for name, payload in result.items():
        path = outdir / f"{name}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    return outdir


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--facts", required=True, help="事实包 JSON")
    ap.add_argument("--outdir", required=True, help="输出目录（dcf.json/epv.json/pen.json/gate.json）")
    args = ap.parse_args()
    try:
        pack = json.loads(pathlib.Path(args.facts).read_text(encoding="utf-8"))
        result = build(pack)
        outdir = write_outputs(result, args.outdir)
    except (GateError, OSError, json.JSONDecodeError) as exc:
        print(f"门禁失败：{exc}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps({"outdir": str(outdir), "checks": len(result["gate"]["checks"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
