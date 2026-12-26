#!/usr/bin/env python3
"""深度估值卡渲染器（卡面结构 v0.21 定稿）。

只负责排版与版面审计，不计算任何金融数据：
  - 输入：deep card JSON（字段见 references/card-layout.md 与本文件内的校验函数）
  - 输出：PNG + 版面审计 JSON（含指标数、footer 可见、横向溢出、雷达/轴标签 bbox 相交检查）
纪律：所有数字必须由上游数字包/事实包提供；本渲染器不联网、不推断金融结论。
"""
from __future__ import annotations

import argparse
import html
import json
import math
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile

CSS = """
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; background: #eef0f3; }
body { width: 750px; font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif; color: #1a1a1e; }
.card { width: 750px; background: #fff; border-radius: 16px; overflow: hidden; }
.hd { background: linear-gradient(135deg, #1f2430 0%, #2c3444 100%); color: #fff; padding: 22px 26px 20px; }
.hd .t { font-size: 26px; font-weight: 700; letter-spacing: .5px; }
.hd .c { font-size: 12px; color: #9aa5b5; margin-top: 3px; }
.hd .r { display: flex; justify-content: space-between; align-items: flex-end; margin-top: 14px; }
.hd .p { font-size: 38px; font-weight: 700; }
.hd .p span { font-size: 14px; color: #9aa5b5; font-weight: 400; margin-left: 5px; }
.hd .m { font-size: 11.5px; color: #b8c1cf; text-align: right; line-height: 1.7; }
.bd { padding: 20px 26px 24px; }
.sec { margin-top: 18px; }
.sec:first-child { margin-top: 0; }
.st { display: flex; align-items: center; gap: 8px; font-size: 15px; font-weight: 700; color: #555; margin-bottom: 10px; }
.st .bar { width: 4px; height: 15px; border-radius: 2px; display: inline-block; }
.bar.gold { background: #b08a3e; } .bar.blue { background: #4a6fa5; }
.bar.gray { background: #8a94a6; } .bar.teal { background: #3f8f7a; } .bar.steel { background: #6b7a8f; }
.krow { display: flex; justify-content: space-between; align-items: flex-start; gap: 14px; padding: 10px 0; border-bottom: 1px dashed #e7e9ed; }
.krow:last-child { border-bottom: none; }
.kl { font-size: 13px; color: #666; }
.kl .sub { font-size: 10.5px; color: #a0a4ab; margin-top: 3px; line-height: 1.5; }
.kv { font-size: 19px; font-weight: 700; white-space: nowrap; }
.kv small { font-size: 11px; color: #8a8f97; font-weight: 400; }
.grid4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; }
.tile { background: #f7f8fa; border: 1px solid #e3e6ea; border-radius: 10px; padding: 10px 12px; }
.tile .tl { font-size: 11px; color: #888; }
.tile .tv { font-size: 17px; font-weight: 700; margin-top: 3px; }
.tile .ts { font-size: 9.5px; color: #a0a4ab; margin-top: 2px; line-height: 1.4; }
.grid3 { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 10px; }
.res { background: #f7f8fa; border: 1px solid #e3e6ea; border-radius: 10px; padding: 10px 12px; }
.res .h { font-size: 11.5px; color: #888; }
.res .n { font-size: 20px; font-weight: 700; margin-top: 2px; }
.res .u { font-size: 10.5px; color: #8a8f97; margin-top: 1px; }
.res .klines { margin-top: 7px; }
.kvline { display: flex; justify-content: space-between; gap: 8px; font-size: 10.5px; color: #8a8f97; line-height: 1.75; }
.kvline b { color: #60656d; font-weight: 600; white-space: nowrap; }
.gridnote { font-size: 10px; color: #a0a4ab; margin-top: 8px; line-height: 1.6; }
.qgrid { display: grid; grid-template-columns: 320px 1fr; gap: 10px; align-items: stretch; }
.qcard { background: #f7f8fa; border: 1px solid #e3e6ea; border-radius: 10px; padding: 12px 14px; display: flex; flex-direction: column; }
.qh { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 11.5px; color: #888; }
.qh b { font-size: 14px; color: #1a1a1e; }
.badge { font-size: 10px; padding: 2px 8px; border-radius: 999px; font-weight: 600; }
.badge.low { background: #e9f5ee; color: #1f7a4d; border: 1px solid #bfe3cf; }
.badge.mid { background: #fdf6e3; color: #8a6a1a; border: 1px solid #eadfae; }
.badge.high { background: #fdeaea; color: #a12d2d; border: 1px solid #eebbbb; }
.qs { font-size: 10px; color: #a0a4ab; margin-top: auto; padding-top: 8px; line-height: 1.55; }
.qbody { display: flex; justify-content: center; padding-top: 2px; }
.tlist { margin-top: 4px; flex: 1 1 auto; display: flex; flex-direction: column; }
.trow { flex: 1 1 0; display: flex; justify-content: space-between; align-items: center; border-bottom: 1px dashed #e7e9ed; font-size: 12.5px; color: #5f646c; }
.trow:last-child { border-bottom: none; }
.trow .ts { font-size: 11.5px; font-weight: 600; }
.ts.ok { color: #1f7a4d; }
.ts.hit { color: #a12d2d; }
.axis { position: relative; height: 88px; background: #f6f7f9; border-radius: 10px; }
.axis .line { position: absolute; left: 2.5%; right: 2.5%; top: 40px; height: 2px; background: #d3d7dd; }
.axis .rowlab { position: absolute; left: 9px; top: 72px; font-size: 9.5px; color: #9aa0a8; letter-spacing: .3px; background: #f6f7f9; }
.axisrows { display: flex; flex-direction: column; gap: 8px; }
.mk { position: absolute; top: 0; transform: translateX(-50%); width: 84px; height: 88px; text-align: center; }
.mk .dot { position: absolute; left: 50%; transform: translateX(-50%); }
.mk .lbl { position: absolute; left: 50%; transform: translateX(-50%); white-space: nowrap; font-size: 10.5px; color: #555; }
.mk .lbl b { font-weight: 700; color: #1a1a1e; }
.tri { width: 0; height: 0; border-left: 5px solid transparent; border-right: 5px solid transparent; border-bottom: 9px solid #b08a3e; background: transparent; }
.circ { width: 9px; height: 9px; border-radius: 50%; background: #4a6fa5; }
.hollow { width: 8px; height: 8px; border-radius: 50%; border: 1.8px solid #8a94a6; background: #fff; }
.vline { width: 2px; height: 32px; background: #1a1a1e; border-radius: 1px; }
.band { position: absolute; top: 35px; height: 10px; background: #dbe1e9; border-radius: 5px; }
.band .cap { position: absolute; top: -2px; width: 1.5px; height: 14px; background: #b7bec9; }
.band .cap.l { left: 0; } .band .cap.r { right: 0; }
.blbl { position: absolute; top: 66px; transform: translateX(-50%); white-space: nowrap; font-size: 10.5px; color: #555; }
.legend { display: flex; flex-wrap: wrap; gap: 14px; align-items: center; font-size: 10.5px; color: #8a8f97; margin-top: 9px; }
.legend .lg { display: inline-flex; align-items: center; gap: 5px; }
.legend .lg i { display: inline-block; position: static; transform: none; }
.legend .lg .tri { border-left-width: 4px; border-right-width: 4px; border-bottom-width: 7px; }
.legend .lg .circ { width: 7px; height: 7px; }
.legend .lg .hollow { width: 8px; height: 8px; border-width: 1.5px; }
.ft { padding: 13px 26px 16px; background: #f7f8fa; border-top: 1px solid #eee; font-size: 10px; color: #b0b3b8; line-height: 1.6; }
"""

SHAPE = {"hurdle": "tri", "epv": "circ", "dcf": "hollow", "price": "vline", "price_h": "vline_h"}
RISK_CLASS = {"低": "low", "中": "mid", "高": "high"}


class CardSchemaError(ValueError):
    """The submitted JSON contains a field of the wrong kind for this card."""


def esc(value):
    if isinstance(value, (dict, list)):
        raise CardSchemaError("escape 只接受标量")
    return html.escape(str(value), quote=True)


def validate(d):
    if not isinstance(d, dict):
        raise CardSchemaError("卡片输入必须是 JSON 对象")
    for key in ("company", "code", "price", "currency", "asof", "market_cap", "amount_unit", "shares"):
        if not isinstance(d.get(key), str) or not d[key].strip():
            raise ValueError(f"缺少或无效字段: {key}")
    basics = d.get("basics")
    if not isinstance(basics, list) or len(basics) != 4:
        raise ValueError("basics 必须为 4 项（TTM PE/PB/ROA/周期属性）")
    core = d.get("core")
    if not isinstance(core, list) or len(core) != 3:
        raise ValueError("core 必须为 3 项（穿透回报率/可持续经营盈利/显性期）")
    models = d.get("models")
    if not isinstance(models, list) or len(models) != 3:
        raise ValueError("models 必须为 3 项（①/②/③）")
    for m in models:
        if not isinstance(m.get("rows"), list) or len(m["rows"]) != 2:
            raise ValueError("每个模型卡必须有 2 行（标签左/数值右）")
        for row in m["rows"]:
            if not isinstance(row, list) or len(row) != 2:
                raise ValueError("模型卡行必须是 [标签, 数值]")
    quality = d.get("quality")
    if not isinstance(quality, dict):
        raise CardSchemaError("缺少 quality")
    cred = quality.get("credibility", {})
    axes = cred.get("axes")
    if not isinstance(axes, list) or len(axes) != 5:
        raise ValueError("可信度雷达必须为 5 轴")
    for axis in axes:
        if not isinstance(axis.get("name"), str) or not axis["name"].strip():
            raise ValueError("雷达轴需要非空 name")
        if isinstance(axis.get("level"), bool) or axis.get("level") not in (1, 2, 3):
            raise ValueError("雷达轴 level 只可 1/2/3")
    traps = quality.get("traps", {})
    items = traps.get("items")
    if not isinstance(items, list) or len(items) != 5:
        raise ValueError("价值陷阱必须为 5 项")
    for item in items:
        if not isinstance(item.get("name"), str) or not isinstance(item.get("hit"), bool):
            raise CardSchemaError("陷阱项需要 name 与布尔 hit")
    axis = d.get("price_axis", {})
    rows = axis.get("rows")
    if rows is not None:
        if not isinstance(rows, list) or len(rows) < 2:
            raise ValueError("多行目标价位轴需要至少 2 行（A 股／H 股）")
        markers = [m for row in rows for m in row.get("markers", [])]
        for row in rows:
            if not isinstance(row.get("label"), str) or not row["label"].strip():
                raise ValueError("多行目标价位轴每行需要 label")
    else:
        markers = axis.get("markers")
    if not isinstance(markers, list) or len(markers) < 4:
        raise ValueError("目标价位轴至少需要 4 个标记（含门槛价/EPV/DCF/现价）")
    kinds = {m.get("kind") for m in markers}
    for kind in ("hurdle", "epv", "dcf", "price"):
        if kind not in kinds:
            raise ValueError(f"目标价位轴缺少标记类型: {kind}")
    for marker in markers:
        if marker.get("kind") not in SHAPE:
            raise ValueError("未知标记类型: " + str(marker.get("kind")))
        try:
            float(marker["value"])
        except (TypeError, ValueError) as exc:
            raise ValueError("标记 value 必须为数值") from exc
    if not isinstance(d.get("footer"), str) or not d["footer"].strip():
        raise ValueError("缺少 footer")
    return d


def radar_svg(axes):
    """5 轴雷达：外圈=高（正向命名），画布 280×190，标签按轴端布点。"""
    n = len(axes)
    cx, cy, radius = 150.0, 95.0, 62.0

    def point(i, r):
        theta = math.radians(-90 + i * 360.0 / n)
        return cx + math.cos(theta) * r, cy + math.sin(theta) * r

    def poly(points, fill, stroke, width, opacity=None):
        pts = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
        extra = f' fill-opacity="{opacity}"' if opacity is not None else ""
        return (f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" '
                f'stroke-width="{width}" stroke-linejoin="round"{extra}/>')

    parts = ['<svg class="radar-svg" viewBox="0 0 280 190" width="280" height="190">']
    for factor in (1 / 3, 2 / 3, 1):
        parts.append(poly([point(i, radius * factor) for i in range(n)], "none", "#dfe2e6" if factor == 1 else "#e6e9ed", 1))
    for i in range(n):
        x, y = point(i, radius)
        parts.append(f'<line x1="{cx:g}" y1="{cy:g}" x2="{x:.2f}" y2="{y:.2f}" stroke="#e6e9ed"/>')
    data = [point(i, radius * axis["level"] / 3) for i, axis in enumerate(axes)]
    parts.append(poly(data, "#4a6fa5", "#4a6fa5", 2, opacity=0.18))
    for x, y in data:
        parts.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="2.5" fill="#4a6fa5"/>')
    for i, axis in enumerate(axes):
        theta = math.radians(-90 + i * 360.0 / n)
        dx, dy = math.cos(theta), math.sin(theta)
        px, py = point(i, radius)
        if dx > 0.35:
            anchor, x, y = "start", px + 8, py + 3
        elif dx < -0.35:
            anchor, x, y = "end", px - 8, py + 3
        else:
            anchor, x = "middle", px
            y = py - 10 if dy < 0 else py + 16
        parts.append(
            f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{anchor}" '
            f'font-size="10" fill="#666">{esc(axis["name"])}</text>'
        )
    parts.append("</svg>")
    return "".join(parts)


LANE_GAP = 6.5
LANES = (52, 8, 66, 80, 94)


def _bands_html(bands, dmin, dmax):
    """情景带：把一组密集点位收成一段浅色横条 + 一个区间标签（不再逐个标数）。"""
    if not bands:
        return "", ""
    span = dmax - dmin
    bars, labels = [], []
    for band in bands:
        x1 = (float(band["from"]) - dmin) / span * 100
        x2 = (float(band["to"]) - dmin) / span * 100
        if x2 < x1:
            x1, x2 = x2, x1
        width = max(x2 - x1, 0.5)
        bars.append(
            f'<div class="band" style="left:{x1:.2f}%;width:{width:.2f}%">'
            f'<span class="cap l"></span><span class="cap r"></span></div>'
        )
        if band.get("label"):
            mid = x1 + width / 2
            labels.append(
                f'<span class="blbl" style="left:{mid:.2f}%">{esc(band["label"])}</span>'
            )
    return "".join(bars), "".join(labels)


def _markers_html(markers, dmin, dmax):
    """单行价格轴上的标记；标签按 6.5% 轴长就近换轨，避免叠字。

    display 为空的标记只画点、不落标签（用于已被情景带收纳的密集点位）。
    """
    out = []
    lanes = {lane: [] for lane in LANES}
    for marker in sorted(markers, key=lambda m: float(m["value"])):
        value = float(marker["value"])
        pos = (value - dmin) / (dmax - dmin) * 100
        kind = marker["kind"]
        shape = SHAPE[kind]
        if not str(marker.get("display", "")).strip():
            out.append(f'<div class="mk" style="left:{pos:.2f}%">'
                       f'<span class="dot {shape}" style="top:35px"></span></div>')
            continue
        if kind == "price":
            dot_top, label_top = 24, 6
            lanes[8].append(pos)
        else:
            dot_top = 35
            label_top = 52
            for lane in LANES:
                if all(abs(pos - p) >= LANE_GAP for p in lanes[lane]):
                    label_top = lane
                    lanes[lane].append(pos)
                    break
        out.append(
            f'<div class="mk" style="left:{pos:.2f}%">'
            f'<span class="dot {shape}" style="top:{dot_top}px"></span>'
            f'<span class="lbl" style="top:{label_top}px">{esc(marker["display"])}</span></div>'
        )
    return "".join(out)


def axis_html(axis):
    """目标价位轴。axis.rows 存在时渲染多行（A/H 各一行），共享同一位置尺度。

    多行的 value 一律是人民币等值——只有 display 换成本币读数，
    这样两行同一物理位置代表同一份内在价值，上下可直接比。
    """
    rows = axis.get("rows")
    markers = [m for row in rows for m in row["markers"]] if rows else axis["markers"]
    values = [float(m["value"]) for m in markers]
    low, high = min(values), max(values)
    span = high - low or 1.0
    pad = span * 0.10
    dmin, dmax = low - pad, high + pad
    if rows:
        blocks = []
        for row in rows:
            band_bars, band_labels = _bands_html(row.get("bands"), dmin, dmax)
            blocks.append(
                f'<div class="axis"><div class="line"></div>'
                f'<span class="rowlab">{esc(row.get("label", ""))}</span>'
                f'{band_bars}{_markers_html(row["markers"], dmin, dmax)}{band_labels}</div>'
            )
        markers_html = f'<div class="axisrows">{"".join(blocks)}</div>'
    else:
        markers_html = ('<div class="axis"><div class="line"></div>'
                        f'{_markers_html(axis["markers"], dmin, dmax)}</div>')
    legend_items = []
    if any(m["kind"] == "hurdle" for m in markers):
        legend_items.append('<span class="lg"><i class="tri"></i>① 资格线</span>')
    if any(m["kind"] == "epv" for m in markers):
        legend_items.append('<span class="lg"><i class="circ"></i>② 底盘</span>')
    if any(m["kind"] == "dcf" for m in markers):
        legend_items.append('<span class="lg"><i class="hollow"></i>③ DCF 情景（显性期 0/3/5/7/10 年）</span>')
    return markers_html, "".join(legend_items)


def render(d):
    d = validate(d)
    basics_html = "".join(
        f'<div class="tile"><div class="tl">{esc(t["label"])}</div>'
        f'<div class="tv">{esc(t["value"])}</div><div class="ts">{esc(t.get("sub", ""))}</div></div>'
        for t in d["basics"]
    )
    core_html = "".join(
        f'<div class="krow"><div class="kl">{esc(row["label"])}'
        f'<div class="sub">{esc(row.get("sub", ""))}</div></div>'
        f'<div class="kv">{esc(row["value"])}'
        f'{" <small>" + esc(row["unit"]) + "</small>" if row.get("unit") else ""}</div></div>'
        for row in d["core"]
    )
    models_html = "".join(
        f'<div class="res"><div class="h">{esc(m["title"])}</div>'
        f'<div class="n">{esc(m["value"])}</div><div class="u">{esc(m["unit"])}</div>'
        f'<div class="klines">' + "".join(
            f'<div class="kvline"><span>{esc(row[0])}</span><b>{esc(row[1])}</b></div>'
            for row in m["rows"]
        ) + "</div></div>"
        for m in d["models"]
    )
    cred = d["quality"]["credibility"]
    traps = d["quality"]["traps"]
    risk = traps.get("risk", "低")
    badge_class = RISK_CLASS.get(risk, "low")
    trap_rows = "".join(
        f'<div class="trow"><span>{esc(item["name"])}</span>'
        f'<span class="ts {"hit" if item["hit"] else "ok"}">'
        f'{"✗ 命中" if item["hit"] else "✓ 未命中"}</span></div>'
        for item in traps["items"]
    )
    markers_html, legend_html = axis_html(d["price_axis"])
    note_html = f'<div class="gridnote">{esc(d["model_note"])}</div>' if d.get("model_note") else ""
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><style>{CSS}</style></head><body>
<div class="card">
  <div class="hd">
    <div class="t">{esc(d["company"])}</div>
    <div class="c">{esc(d["code"])} · {esc(d.get("card_title", "深度估值卡"))}</div>
    <div class="r">
      <div class="p">{esc(d["price"])}<span>{esc(d["currency"])}</span></div>
      <div class="m">{esc(d["asof"])} ｜ 整体市值 {esc(d["market_cap"])}<br>金额单位：{esc(d["amount_unit"])} ｜ 总股本 {esc(d["shares"])}</div>
    </div>
  </div>
  <div class="bd">
    <div class="sec">
      <div class="st"><span class="bar steel"></span>基础指标</div>
      <div class="grid4">{basics_html}</div>
    </div>
    <div class="sec">
      <div class="st"><span class="bar gold"></span>财务核心指标</div>
      {core_html}
    </div>
    <div class="sec">
      <div class="st"><span class="bar blue"></span>三模型结果</div>
      <div class="grid3">{models_html}</div>
      {note_html}
    </div>
    <div class="sec">
      <div class="st"><span class="bar teal"></span>质量体检</div>
      <div class="qgrid">
        <div class="qcard">
          <div class="qh"><span>{esc(cred.get("label", "穿透回报外推可信度"))}</span><span><b>{esc(cred.get("level", "中"))}</b></span></div>
          <div class="qbody">{radar_svg(cred["axes"])}</div>
          <div class="qs">内圈低 → 外圈高</div>
        </div>
        <div class="qcard">
          <div class="qh"><span>{esc(traps.get("title", "价值陷阱"))}</span><span class="badge {badge_class}">{traps.get("hits", 0)}/5 命中 · {esc(risk)}</span></div>
          <div class="tlist">{trap_rows}</div>
        </div>
      </div>
    </div>
    <div class="sec">
      <div class="st"><span class="bar gray"></span>{esc(d["price_axis"].get("title", "目标价位"))}</div>
      <div class="axis-wrap">{markers_html}</div>
      <div class="legend">{legend_html}</div>
    </div>
  </div>
  <div class="ft">{esc(d["footer"])}</div>
</div></body></html>"""


AUDIT_JS = r"""<script>
window.addEventListener('load', async () => {
  await document.fonts.ready;
  const card = document.querySelector('.card').getBoundingClientRect();
  const footer = document.querySelector('.ft').getBoundingClientRect();
  const overflow = [...document.querySelectorAll('.tile,.krow,.res,.qcard,.axis,.legend,.ft,.st,.hd')]
    .filter(e => e.scrollWidth > e.clientWidth + 1)
    .map(e => ({element:e.className,scrollWidth:e.scrollWidth,clientWidth:e.clientWidth}));
  const overlapPairs = (nodes) => {
    const rects = nodes.map(n => ({text:(n.textContent||'').trim(), r:n.getBoundingClientRect()}));
    const hits = [];
    for (let i=0;i<rects.length;i++) for (let j=i+1;j<rects.length;j++) {
      const a=rects[i].r,b=rects[j].r;
      if (a.right>b.left+1 && b.right>a.left+1 && a.bottom>b.top+1 && b.bottom>a.top+1)
        hits.push([rects[i].text, rects[j].text]);
    }
    return hits;
  };
  const radarLabels = [...document.querySelectorAll('.radar-svg text')];
  const axisLabels = [...document.querySelectorAll('.mk .lbl')];
  const axisOut = axisLabels.filter(e => {
    const box = e.closest('.axis'); if (!box) return true;
    const r=e.getBoundingClientRect(), b=box.getBoundingClientRect();
    return r.left < b.left-1 || r.right > b.right+1 || r.top < b.top-1 || r.bottom > b.bottom+1;
  }).map(e => (e.textContent||'').trim());
  const result = {
    content_height: Math.ceil(card.bottom + 24), viewport_height: innerHeight,
    viewport_width: innerWidth, footer_bottom: footer.bottom,
    footer_visible: footer.bottom <= innerHeight && footer.left >= 0 && footer.right <= innerWidth,
    tiles_rendered: document.querySelectorAll('.tile').length,
    core_rows_rendered: document.querySelectorAll('.krow').length,
    models_rendered: document.querySelectorAll('.res').length,
    trap_rows_rendered: document.querySelectorAll('.trow').length,
    axis_markers_rendered: document.querySelectorAll('.mk').length,
    radar_labels: radarLabels.length,
    radar_label_overlaps: overlapPairs(radarLabels),
    axis_label_overlaps: overlapPairs(axisLabels),
    axis_labels_out_of_bounds: axisOut,
    horizontal_overflow: overflow
  };
  const node=document.createElement('pre'); node.id='card-audit'; node.style.display='none';
  node.textContent=JSON.stringify(result); document.body.append(node);
});
</script>"""


def screenshot(data, out_path, scale=2, chrome=None):
    if isinstance(scale, bool) or not isinstance(scale, int) or not 1 <= scale <= 4:
        raise ValueError("scale 需要为 1–4 的整数")
    executable = chrome or os.environ.get("CHROME_BIN")
    if not executable or not pathlib.Path(executable).is_absolute() or not pathlib.Path(executable).is_file():
        raise ValueError("请通过 --chrome 或 CHROME_BIN 提供浏览器可执行文件的绝对路径")
    if sys.platform == "darwin":
        import pwd
        if pathlib.Path.home().resolve() != pathlib.Path(pwd.getpwuid(os.getuid()).pw_dir).resolve():
            raise ValueError("在临时 HOME 中仅允许执行离线计算，不启动浏览器")
    out_path = pathlib.Path(out_path).expanduser().resolve()
    if out_path.suffix.lower() != ".png":
        raise ValueError("输出文件必须为 .png")
    with tempfile.TemporaryDirectory(prefix="deep-card-") as temporary:
        folder = pathlib.Path(temporary)
        page = folder / "card.html"
        page.write_text(render(data).replace("</body>", AUDIT_JS + "</body>"), encoding="utf-8")
        common = [executable, "--headless=new", "--use-mock-keychain", "--password-store=basic",
                  "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                  "--no-default-browser-check", f"--user-data-dir={folder/'profile'}",
                  "--disable-background-networking", "--disable-extensions",
                  f"--force-device-scale-factor={scale}"]

        def measure(height):
            result = subprocess.run(common + [f"--window-size=750,{height}", "--virtual-time-budget=1500",
                                              "--dump-dom", page.as_uri()],
                                    check=False, capture_output=True, text=True, timeout=60)
            match = re.search(r'<pre id="card-audit"[^>]*>(.*?)</pre>', result.stdout, re.DOTALL)
            if result.returncode or not match:
                raise ValueError("无法测量卡片版面: " + result.stderr[-500:])
            return json.loads(html.unescape(match.group(1)))

        first = measure(1600)
        chrome_inset = 1600 - first["viewport_height"]
        height = max(400, first["content_height"] + max(0, chrome_inset) + 2)
        if height * scale > 30000:
            raise ValueError("卡片过长，请拆分内容；不会截断成品")
        audit = measure(height)
        expected = {
            "tiles_rendered": len(data["basics"]),
            "core_rows_rendered": len(data["core"]),
            "models_rendered": len(data["models"]),
            "trap_rows_rendered": len(data["quality"]["traps"]["items"]),
            "axis_markers_rendered": sum(
                len(row.get("markers", [])) for row in data["price_axis"]["rows"]
            ) if data["price_axis"].get("rows") else len(data["price_axis"]["markers"]),
            "radar_labels": len(data["quality"]["credibility"]["axes"]),
        }
        problems = {key: audit.get(key) for key, want in expected.items() if audit.get(key) != want}
        if (not audit["footer_visible"] or audit["horizontal_overflow"] or problems
                or audit["radar_label_overlaps"] or audit["axis_label_overlaps"] or audit["axis_labels_out_of_bounds"]):
            raise ValueError("卡片版面检查失败: " + json.dumps(
                {"audit": audit, "problems": problems}, ensure_ascii=False))
        png = folder / "fresh.png"
        result = subprocess.run(common + [f"--window-size=750,{height}", "--virtual-time-budget=1500",
                                          f"--screenshot={png}", page.as_uri()],
                                check=False, capture_output=True, text=True, timeout=60)
        if result.returncode or not png.is_file():
            raise ValueError("截图失败: " + result.stderr[-500:])
        raw = png.read_bytes()
        if raw[:8] != b"\x89PNG\r\n\x1a\n":
            raise ValueError("截图不是有效 PNG")
        width, pixels_high = struct.unpack(">II", raw[16:24])
        if width != 750 * scale or pixels_high < math.ceil(audit["content_height"] * scale):
            raise ValueError("截图尺寸不足，拒绝保存裁切图")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(png, out_path)
        audit.update(output=str(out_path), pixel_width=width, pixel_height=pixels_high, scale=scale)
        return audit


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="deep card JSON 路径")
    ap.add_argument("--out", required=True, help="输出 PNG 路径")
    ap.add_argument("--scale", type=int, default=2, help="像素倍率（默认 2）")
    ap.add_argument("--chrome", help="Chrome/Chromium 可执行文件（或 CHROME_BIN）")
    args = ap.parse_args()
    try:
        data = json.loads(pathlib.Path(args.data).read_text(encoding="utf-8"))
        audit = screenshot(data, args.out, args.scale, args.chrome)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"出卡失败: {exc}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(audit, ensure_ascii=False))


if __name__ == "__main__":
    main()
