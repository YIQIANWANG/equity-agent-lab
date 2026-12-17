#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""三引擎数字包 → 深度估值卡 JSON（卡面契约 v0.21）。

只做取数与格式化；不重算金融口径。输出可直接交给 scripts/deep_card.py 渲染。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def dec(value, name):
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError):
        raise ValueError(f"{name} 不是有效数值: {value!r}")


def q(value, places):
    return dec(value, "value").quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def pct(value, places=2, sign=False, trim=False):
    number = q(value, places)
    if sign and number > 0:
        prefix = "+"
    else:
        prefix = ""
    text = f"{number}"
    if trim and "." in text:
        text = text.rstrip("0").rstrip(".")
    return f"{prefix}{text}%"


def sig4(value):
    """四位有效数字显示（方木口径 2026-10-21：123.4 与 33.34 都是 4 位有效数字；
    此前写死一位小数，把 33.34 砍成 33.3 暴露了规则缺失）"""
    d = dec(value, "value")
    if d == 0:
        return q(d, 4)
    places = max(3 - d.adjusted(), 0)
    return q(d, places)


def num(value, places=2, trim=False):
    number = q(value, places)
    text = f"{number}"
    if trim and "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def build_card(facts, dcf, epv, pen):
    quote = facts["quote"]
    anchor = facts["anchor"]
    basics = facts["basics"]
    wacc = facts["wacc"]
    dcf_meta = dcf["meta"]

    price = dec(quote["price"], "quote.price")
    target = pen.get("target_price")
    if target is None:
        raise ValueError("①精算门槛价缺失（target_price=None），不能出卡")
    target = dec(target, "pen.target_price")
    precise = dec(pen["precise_return_pct"], "pen.precise_return_pct")
    hurdle = dec(pen["hurdle_pct"], "pen.hurdle_pct")
    payout = dec(pen["payout_pct"], "pen.payout_pct")
    buyback = pen.get("buyback_average")
    buyback_text = "未取得" if buyback is None else num(buyback, 2, trim=True) + "（近3年均值）"

    epv_per = dec(epv["epv"]["per"], "epv.per")
    cap_rate = epv.get("reverse", {}).get("implied_cap_rate")
    if cap_rate is None:
        raise ValueError("EPV 反推隐含资本化率缺失")
    growth_premium = price / epv_per - Decimal("1")

    dcf_per = dec(dcf["main"]["per"], "dcf.main.per")
    dcf_wacc = dec(dcf["wacc"], "dcf.wacc")
    dcf_g = dec(dcf_meta["g"], "dcf.g")
    years = int(dcf_meta["years"])
    g_start = dec(dcf_meta["g_start"], "dcf.g_start")
    scan = dcf["scan"]
    scan_values = {int(k): dec(v["per"], f"dcf.scan.{k}") for k, v in scan.items() if v}

    window = epv["steps"]["s1"].get("window")
    window_text = f"{window[0]}–{window[1]}" if isinstance(window, list) and len(window) == 2 else "近5年"

    model_target = q(target, 2)
    epv_display = q(epv_per, 2)
    # 精度自适应：≥200 元用 0 位（宁德 318 基线不漂），<200 元用 1 位（中国移动 123.4 才看得出落在 120–125 带内）
    dcf_display = sig4(dcf_per)

    # 轴标签精度自适应（2026-10-22 中国电信实测：写死 0 位会把现价 6.72 显示成「7」、
    # 门槛价 7.92 显示成「8」，低价股观众会直接读错）：按现价量级统一决定
    # ≥100 元→0 位（宁德 318 基线不漂）｜10–100 元→1 位｜<10 元→2 位
    axis_places = 0 if price >= 100 else (1 if price >= 10 else 2)

    def axis_display(value):
        return f"{q(value, axis_places)}"

    markers = [
        {"kind": "hurdle", "value": float(target), "display": f"{axis_display(target)} ①"},
        {"kind": "epv", "value": float(epv_per), "display": f"{axis_display(epv_per)} ②"},
    ]
    # A+H 双上市：H 股单独一行（可选，facts.quote.h_leg）；row 内 value 一律人民币等值
    h_leg = quote.get("h_leg") if isinstance(quote.get("h_leg"), dict) else None
    for year in sorted(scan_values):
        markers.append({"kind": "dcf", "value": float(scan_values[year]), "display": axis_display(scan_values[year])})
    markers.append({"kind": "price", "value": float(price), "display": f"{axis_display(price)} 现价"})
    markers.sort(key=lambda item: item["value"])

    axis_rows = None
    if h_leg:
        fx = dec(h_leg["fx"], "quote.h_leg.fx")
        h_hurdle = dec(h_leg["hurdle_cny"], "quote.h_leg.hurdle_cny")
        h_price = dec(h_leg["price_cny"], "quote.h_leg.price_cny")
        scan_lo, scan_hi = min(scan_values.values()), max(scan_values.values())
        # 显性期 5 档差异小，收进情景带：点保留、数字只标区间，避免 5 个近邻标签上下来回跳
        a_markers = [dict(m) for m in markers]
        for item in a_markers:
            if item["kind"] == "dcf":
                item["display"] = ""
        # H 股行标签精度同理，按港元现价量级决定（低价的 4.365 港元须给到 2 位）
        h_axis_places = 0 if (h_price / fx) >= 100 else (1 if (h_price / fx) >= 10 else 2)
        h_markers = [
            {"kind": "hurdle", "value": float(h_hurdle),
             "display": f"{num(h_hurdle / fx, h_axis_places)} ①"},
            {"kind": "epv", "value": float(epv_per),
             "display": f"{num(epv_per / fx, h_axis_places)} ②"},
        ]
        for year in sorted(scan_values):
            h_markers.append({"kind": "dcf", "value": float(scan_values[year]), "display": ""})
        h_markers.append({"kind": "price", "value": float(h_price),
                          "display": f"{num(h_price / fx, 2)} 现价"})
        h_markers.sort(key=lambda item: item["value"])
        axis_rows = [
            {"label": "A 股 · 人民币", "markers": a_markers,
             "bands": [{"from": float(scan_lo), "to": float(scan_hi),
                        "label": f"③ {q(scan_lo, 0)}–{q(scan_hi, 0)}"}]},
            {"label": "H 股 · 港元", "markers": h_markers,
             "bands": [{"from": float(scan_lo), "to": float(scan_hi),
                        "label": f"③ {q(scan_lo / fx, 0)}–{q(scan_hi / fx, 0)}"}]},
        ]

    quality = facts["card_quality"]
    # 来源展示使用本次事实包，不继承旧案例年份、币种或底稿路径。
    footer = facts.get("footer_text") or (
        f"来源：腾讯行情（{anchor['price_asof']} 收盘 {num(price, 2)}）；"
        f"{facts['company']} {anchor['report_cutoff']}；"
        f"分配门槛参考利率 {num(facts['penetration']['rf']['pct'], 4)}%／"
        f"WACC Rf（{wacc.get('rf_currency', facts['report_currency'])}）{pct(dec(wacc['rf'], 'wacc.rf') * 100)}（{wacc['asof']}）；"
        f"来源与参数依据见本次事实包｜"
        f"模型演算，非预测，不构成投资建议"
    )

    return {
        "company": facts["company"],
        "code": facts["code"],
        "card_title": facts.get("card_title", "深度估值卡"),
        "price": num(price, 2),
        "currency": facts["quote_currency"],
        "asof": anchor["price_asof"],
        "market_cap": f"{q(quote['market_cap'], 0):,} 亿",
        "amount_unit": facts["amount_unit"],
        "shares": f"{num(quote['shares'], 2, trim=True)} 亿股",
        "basics": [
            {"label": "TTM PE", "value": num(basics["pe_ttm"], 1), "sub": "归母口径"},
            {"label": "PB", "value": num(basics["pb"], 1), "sub": "最新报告期"},
            {"label": "ROA（TTM）", "value": pct(dec(basics["roa_ttm"], "basics.roa") * 100, 1),
             "sub": "归母净利/期末总资产"},
            {"label": "周期属性", "value": basics["cycle"], "sub": basics.get("cycle_note", "")},
        ],
        "core": [
            {"label": "股东穿透回报率", "value": pct(precise, 2),
             "sub": f"基于精算现金回报/现价（实效性门槛 {pct(hurdle, 2)}）"},
            {"label": "可持续经营盈利", "value": num(epv["steps"]["C"], 2), "unit": "亿元/年",
             "sub": f"正常化·{window_text} 跨周期均值"},
            {"label": "显性期", "value": str(years), "unit": "年",
             "sub": f"DCF 成长证据下沿，{pct(g_start * 100, 0)} → 永续 {pct(dcf_g * 100, 0)}"},
        ],
        "models": [
            {"title": "① 股东穿透回报", "value": f"{model_target}", "unit": "门槛价（元/股）",
             "rows": [["股息支付率", pct(payout, 2, trim=True)], ["注销回购", buyback_text]]},
            {"title": "② 盈利能力价值" if float(epv.get('g', facts.get('epv', {}).get('g', 0))) == 0 else "② 增长调整盈利价值",
             "value": f"{epv_display}", "unit": f"元/股 · g={float(epv.get('g', facts.get('epv', {}).get('g', 0))):.1%}",
             "rows": [["市价溢价", pct(growth_premium * 100, 0, sign=True)],
                      ["隐含资本化率", pct(cap_rate * 100, 2)]]},
            {"title": "③ 成长定价 DCF", "value": f"{dcf_display}", "unit": f"每股（{years}年版，元）",
             "rows": [["WACC（加权平均资本成本）", pct(dcf_wacc * 100, 2)],
                      ["g（永续增长率）", pct(dcf_g * 100, 0)]]},
        ],
        "model_note": facts.get("card_note", ""),
        "quality": quality,
        "price_axis": build_price_axis(markers, h_leg, axis_rows),
        "footer": footer,
    }


def build_price_axis(markers, h_leg=None, rows=None):
    """目标价位轴。A+H 双上市时改渲染两行（A 股人民币／H 股港元），共享位置尺度。"""
    if rows:
        discount = dec(h_leg["discount_pct"], "quote.h_leg.discount_pct")
        return {
            "title": f"目标价位（上 A 股人民币／下 H 股港元）｜H 股较 A 股折价 {pct(discount * 100, 1)}",
            "rows": rows,
        }
    return {"title": "目标价位", "markers": markers}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--facts", required=True)
    ap.add_argument("--dcf", required=True)
    ap.add_argument("--epv", required=True)
    ap.add_argument("--pen", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    try:
        load = lambda p: json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
        card = build_card(load(args.facts), load(args.dcf), load(args.epv), load(args.pen))
        out = pathlib.Path(args.out).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (ValueError, KeyError, OSError, json.JSONDecodeError) as exc:
        print(f"装配失败：{exc}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps({"card": str(out)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
