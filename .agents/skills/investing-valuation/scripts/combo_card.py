#!/usr/bin/env python3
"""Validated quick-valuation card renderer; no financial calculations.

Run with --data <card.json> --out <card.png> [--scale 2] [--chrome <binary>].
New inputs use sections with title/bar/metrics; metrics require label/value and
status in ok/warn/bad/unknown (missing defaults to unknown). Legacy sec1/sec2
or top-level metrics are converted, but mixed schemas fail rather than drop
values. v_ratio and pos_pct may be finite numbers or null; the value axis
expands beyond 100 without changing the user's hurdle rate. card_title is an
optional plain-text title. An optional radar block draws a static multi-axis
overview (levels 1–3, presentation only, never scored). All display strings are escaped.

CLI success is a JSON layout audit after measuring the full document,
checking metric count/footer/overflow, and validating a newly captured PNG.
Runtime scratch/profile state is isolated under the selected temporary directory.
"""
import argparse
import copy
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
* { margin: 0; padding: 0; box-sizing: border-box; }
body { width: 750px; font-family: "PingFang SC", "Hiragino Sans GB", sans-serif; background: #f2f3f5; padding: 24px; color: #1a1a1e; }
.card { background: #fff; border-radius: 20px; overflow: hidden; box-shadow: 0 8px 30px rgba(0,0,0,0.08); }
.header { background: linear-gradient(135deg, #1f2430 0%, #2c3444 100%); padding: 28px 30px 24px; color: #fff; }
.header .title { font-size: 30px; font-weight: 700; letter-spacing: 1px; }
.header .code { font-size: 15px; color: #9aa5b5; margin-top: 4px; }
.header .row { display: flex; justify-content: space-between; align-items: flex-end; margin-top: 18px; }
.header .price { font-size: 44px; font-weight: 700; }
.header .price span { font-size: 16px; color: #9aa5b5; font-weight: 400; margin-left: 6px; }
.header .meta { font-size: 14px; color: #b8c1cf; text-align: right; line-height: 1.7; }
.body { padding: 26px 30px 30px; }
.sec-title { font-size: 16px; font-weight: 700; color: #555; margin: 20px 0 12px; display: flex; align-items: center; gap: 8px; }
.sec-title .bar { width: 4px; height: 16px; border-radius: 2px; }
.sec-title .tag { font-size: 11px; color: #fff; padding: 2px 8px; border-radius: 10px; font-weight: 600; }
.sec-title:first-child { margin-top: 0; }
.grid { display: grid; grid-template-columns: minmax(0,1fr) minmax(0,1fr); gap: 12px; }
.metric { background: #f7f8fa; border-radius: 14px; padding: 14px 16px; border: 1.5px solid transparent; position: relative; }
.metric.ok { border-color: #2e9e6b; } .metric.warn { border-color: #d99a2b; } .metric.bad { border-color: #d64545; }
.metric .label { font-size: 13px; color: #888; }
.metric .val { font-size: 26px; font-weight: 700; margin-top: 4px; }
.metric .val small { font-size: 13px; color: #888; font-weight: 400; }
.metric .std { font-size: 11px; color: #aaa; margin-top: 2px; line-height: 1.5; }
.metric .flag { position: absolute; top: 10px; right: 12px; font-size: 20px; }
.vbar { margin-top: 10px; height: 26px; background: #f0f1f3; border-radius: 13px; position: relative; }
.vbar .fill { position: absolute; top: 0; left: 0; height: 100%; border-radius: 13px; background: linear-gradient(90deg, #d64545, #e8a24a); }
.vbar .tick { position: absolute; top: -3px; width: 3px; height: 32px; background: #1a1a1e; border-radius: 2px; }
.vbar .labels { display: flex; justify-content: space-between; font-size: 12px; color: #888; margin-top: 6px; }
.posbar { margin-top: 10px; height: 12px; background: linear-gradient(90deg, #2e9e6b, #e8c36a, #d64545); border-radius: 6px; position: relative; }
.posbar .dot { position: absolute; top: -5px; width: 22px; height: 22px; background: #1a1a1e; border-radius: 50%; border: 3px solid #fff; box-shadow: 0 2px 6px rgba(0,0,0,0.3); }
.poslabels { display: flex; justify-content: space-between; font-size: 12px; color: #888; margin-top: 8px; }
.verdict { margin-top: 22px; border-radius: 16px; padding: 18px 20px; text-align: center; }
.verdict.green { background: linear-gradient(135deg, #e8f7ef, #d3f0e1); border: 2px solid #2e9e6b; }
.verdict.red { background: linear-gradient(135deg, #fdeaea, #f8d5d5); border: 2px solid #d64545; }
.verdict.yellow { background: linear-gradient(135deg, #fdf6e3, #f8ecc9); border: 2px solid #d99a2b; }
.verdict.green .big { color: #1f7a4d; } .verdict.red .big { color: #a12d2d; } .verdict.yellow .big { color: #8a6a1a; }
.verdict .big { font-size: 32px; font-weight: 800; }
.verdict .sub { font-size: 13px; margin-top: 4px; }
.verdict.green .sub { color: #3a8a5f; } .verdict.red .sub { color: #b05050; } .verdict.yellow .sub { color: #9a7b2a; }
.quote { margin-top: 16px; background: #faf6ec; border-left: 4px solid #c9a86a; border-radius: 0 12px 12px 0; padding: 14px 16px; font-size: 14px; color: #4d4637; line-height: 1.7; }
.note { margin-top: 14px; font-size: 12px; color: #999; line-height: 1.6; }
.footer { padding: 16px 30px 20px; background: #f7f8fa; font-size: 11px; color: #b0b3b8; line-height: 1.6; border-top: 1px solid #eee; }
.metric.unknown { border-color: #b6bbc3; }
.verdict.gray { background: #f1f2f4; border: 2px solid #b6bbc3; color: #626976; }
.labels { display:flex; justify-content:space-between; gap:16px; font-size:12px; color:#737985; margin-top:9px; }
.chart-legend { display:flex; flex-direction:column; gap:4px; font-size:12px; line-height:1.6; color:#737985; margin-top:9px; }
.chart-legend span { min-width:0; overflow-wrap:anywhere; }
.chart-detail,.chart-empty { font-size:12px; line-height:1.6; color:#737985; margin-top:8px; }
.metric,.header .row > * { min-width:0; }
.metric,.note,.footer,.quote,.verdict,.header,.sec-title,.labels,.poslabels { overflow-wrap:anywhere; }
.metric .label { padding-right:20px; }
.radar-card { background:#f7f8fa; border-radius:14px; padding:16px 18px; border:1.5px solid #dfe2e6; margin-top:12px; position:relative; display:flex; align-items:center; gap:10px; }
.radar-card .radar-left { width:258px; flex:none; min-width:0; }
.radar-card .label { font-size:13px; color:#888; padding-right:20px; }
.radar-card .val { font-size:26px; font-weight:700; margin-top:4px; }
.radar-card .val small { font-size:13px; color:#888; font-weight:400; }
.radar-card .std { font-size:11px; color:#aaa; margin-top:6px; line-height:1.6; }
.radar-card .radar-right { flex:1; display:flex; justify-content:center; min-width:0; }
.radar-card svg { font-family:inherit; }
.radar-card,.radar-card .radar-left { overflow-wrap:anywhere; }
.note,.quote,.footer { white-space:pre-line; }
"""

FLAG = {"ok": "✅", "warn": "⚠️", "bad": "❌", "unknown": "—"}
CLS = {key: key for key in FLAG}


class CardSchemaError(ValueError):
    """The submitted JSON contains a field of the wrong kind for this card."""


def normalize_data(data):
    """Validate display inputs; never infer financial results or green status."""
    if not isinstance(data, dict):
        raise CardSchemaError("卡片输入必须是 JSON 对象")
    d = copy.deepcopy(data)
    if "sections" in d and any(key in d for key in ("sec1", "sec2", "metrics")):
        raise ValueError("不能混用 sections 与旧格式指标，避免静默遗漏")
    for key in ("name", "price"):
        if key not in d or d[key] is None or not str(d[key]).strip():
            raise ValueError(f"缺少卡片字段: {key}")
    if "sections" not in d:
        if "sec1" in d or "sec2" in d:
            d["sections"] = [
                {"title": d.get(f"{key}_title", title),
                 "bar": d.get(f"{key}_bar", "#4a6fa5"), "metrics": d[key]}
                for key, title in (("sec1", "资产视角"), ("sec2", "现金视角"))
                if d.get(key)
            ]
        elif "metrics" in d:
            d["sections"] = [{"title": "现金视角", "metrics": d["metrics"]}]
    if not isinstance(d.get("sections"), list) or not d["sections"]:
        raise ValueError("卡片至少需要一个非空 sections 指标区")
    unavailable = {"", "未取得", "未披露", "未核验", "不适用", "N/A", "—", "-"}
    for section in d["sections"]:
        if not isinstance(section, dict) or not isinstance(section.get("metrics"), list) or not section["metrics"]:
            raise ValueError("每个 sections 项需要非空 metrics 数组")
        for metric in section["metrics"]:
            if not isinstance(metric, dict) or not isinstance(metric.get("label"), str) or not metric["label"].strip() or "value" not in metric:
                raise ValueError("每项指标必须包含 label 和 value")
            value = metric["value"]
            if value is not None and (isinstance(value, bool) or not isinstance(value, (str, int, float)) or isinstance(value, float) and not math.isfinite(value)):
                raise ValueError("指标 value 必须为文字、有限数字或 null")
            status = metric.get("status", "unknown")
            if status not in FLAG:
                raise ValueError(f"无效指标状态: {status}")
            if metric["value"] is None or str(metric["value"]).strip() in unavailable:
                metric["value"] = "未取得" if metric["value"] is None else metric["value"]
                status = "unknown"
            metric["status"] = status
    for key in ("v_ratio", "pos_pct"):
        if key in d and d[key] is not None:
            if isinstance(d[key], bool):
                raise ValueError(f"{key} 必须为有限数值或 null")
            try:
                number = float(d[key])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key} 必须为有限数值或 null") from exc
            if not math.isfinite(number):
                raise ValueError(f"{key} 必须为有限数值或 null")
            d[key] = number
    for key, count in (("v_labels", 2), ("pos_labels", 3)):
        if key in d and (not isinstance(d[key], list) or len(d[key]) != count):
            raise ValueError(f"{key} 必须包含 {count} 个标签")
    if d.get("verdict_color", "gray") not in {"green", "red", "yellow", "gray"}:
        raise ValueError("无效 verdict_color")
    def escaped(value):
        if isinstance(value, str):
            return html.escape(value, quote=True)
        if isinstance(value, list):
            return [escaped(item) for item in value]
        if isinstance(value, dict):
            return {key: escaped(item) for key, item in value.items()}
        return value
    for section in d["sections"]:
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", section.get("bar", "#4a6fa5")):
            raise ValueError("指标区 bar 颜色必须为 #RRGGBB")
    radar = d.get("radar")
    if radar is not None:
        if not isinstance(radar, dict):
            raise ValueError("radar 必须为对象")
        for key in ("label", "level"):
            if not isinstance(radar.get(key), str) or not radar[key].strip():
                raise ValueError(f"radar.{key} 必须为非空文字")
        if radar.get("sub") is not None and not isinstance(radar["sub"], str):
            raise ValueError("radar.sub 必须为文字")
        notes = radar.get("notes", [])
        if not isinstance(notes, list) or any(not isinstance(line, str) for line in notes):
            raise ValueError("radar.notes 必须为文字数组")
        border = radar.get("border", "#dfe2e6")
        if not isinstance(border, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", border):
            raise ValueError("radar.border 必须为 #RRGGBB")
        axes = radar.get("axes")
        if not isinstance(axes, list) or not 3 <= len(axes) <= 8:
            raise ValueError("radar.axes 需要 3–8 个轴")
        for axis in axes:
            if not isinstance(axis, dict) or not isinstance(axis.get("name"), str) or not axis["name"].strip():
                raise ValueError("radar.axes 每项需要非空 name")
            if isinstance(axis.get("level"), bool) or axis.get("level") not in (1, 2, 3):
                raise ValueError("radar.axes level 只可 1/2/3（低/中/高）")
            if axis.get("note") is not None and not isinstance(axis["note"], str):
                raise ValueError("radar.axes note 必须为文字")
    return escaped(d)


def metrics_html(items):
    return "".join(
        f'<div class="metric {CLS.get(m.get("status","unknown"))}"><div class="flag">{FLAG.get(m.get("status","unknown"))}</div>'
        f'<div class="label">{m["label"]}</div><div class="val">{m["value"]}</div>'
        f'<div class="std">{m.get("std","")}</div></div>'
        for m in items)


def radar_svg(axes):
    """Static multi-axis radar; levels are pre-verified 1–3 and carry no scoring."""
    cx, cy, radius = 182, 160, 88
    count = len(axes)

    def point(i, r):
        theta = math.radians(-90 + i * 360 / count)
        return cx + math.cos(theta) * r, cy + math.sin(theta) * r

    def poly(points, fill, stroke, width, opacity=None):
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
        extra = f' fill-opacity="{opacity}"' if opacity is not None else ""
        return (f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" '
                f'stroke-width="{width}" stroke-linejoin="round"{extra}/>')

    parts = ['<svg viewBox="0 0 380 320" width="380" height="320">']
    for factor in (1 / 3, 2 / 3, 1):
        parts.append(poly([point(i, radius * factor) for i in range(count)], "none", "#e3e5e9", 1))
    for i in range(count):
        x, y = point(i, radius)
        parts.append(f'<line x1="{cx}" y1="{cy}" x2="{x:.1f}" y2="{y:.1f}" stroke="#e8eaee" stroke-width="1"/>')
    data_points = [point(i, radius * axis["level"] / 3) for i, axis in enumerate(axes)]
    parts.append(poly(data_points, "#4a6fa5", "#4a6fa5", 2, opacity=0.28))
    for x, y in data_points:
        parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.2" fill="#4a6fa5"/>')
    for i, axis in enumerate(axes):
        theta = math.radians(-90 + i * 360 / count)
        dx, dy = math.cos(theta), math.sin(theta)
        lx, ly = point(i, radius + 12)
        anchor = "start" if dx > 0.35 else ("end" if dx < -0.35 else "middle")
        y1 = ly - 10 if dy < -0.5 else ly - 1
        parts.append(f'<text x="{lx:.1f}" y="{y1:.1f}" text-anchor="{anchor}" font-size="12" font-weight="600" fill="#555">{axis["name"]}</text>')
        if axis.get("note"):
            parts.append(f'<text x="{lx:.1f}" y="{y1 + 14:.1f}" text-anchor="{anchor}" font-size="10.5" fill="#999">{axis["note"]}</text>')
    parts.append("</svg>")
    return "".join(parts)


def render(d):
    d = normalize_data(d)
    radar_html = ""
    radar = d.get("radar")
    if radar:
        sub = f' <small>· {radar["sub"]}</small>' if radar.get("sub") else ""
        notes_html = "".join(f'<div class="std">{line}</div>' for line in radar.get("notes", []))
        radar_html = (
            f'<div class="radar-card" style="border-color:{radar.get("border", "#dfe2e6")};">'
            f'<div class="radar-left"><div class="label">{radar["label"]}</div>'
            f'<div class="val">{radar["level"]}{sub}</div>{notes_html}</div>'
            f'<div class="radar-right">{radar_svg(radar["axes"])}</div></div>'
        )
    sections_html = ""
    for index, s in enumerate(d.get("sections", [])):
        bar = s.get("bar", "#4a6fa5")
        sections_html += (
            f'<div class="sec-title"><div class="bar" style="background:{bar};"></div>'
            f'{s.get("title","")}</div>'
            f'<div class="grid">{metrics_html(s.get("metrics", []))}</div>'
        )
        if index == 0 and radar_html:
            sections_html += radar_html
    vl = d.get("v_labels", ["0", "现价"])
    pl = d.get("pos_labels", ["低", "现价", "高"])
    ratio = d.get("v_ratio")
    position = d.get("pos_pct")
    if ratio is not None:
        axis_max = max(100.0, ratio)
        fill = max(0.0, ratio) / axis_max * 100
        current_tick = 100.0 / axis_max * 100
        value_chart = (
            f'<div class="vbar" data-ratio="{ratio:g}" data-axis-max="{axis_max:g}">'
            f'<div class="fill" style="width:{fill:g}%;"></div>'
            f'<div class="tick" style="left:calc({current_tick:g}% - {3*current_tick/100:g}px);"></div></div>'
            f'<div class="chart-legend value-legend"><span>色带终点：{vl[0]}</span><span>黑色竖线：{vl[1]}</span></div>'
            f'<div class="chart-detail">门槛价 / 现价：{ratio:g}%（数轴 0–{axis_max:g}%，现价刻度 100%）</div>'
        )
    else:
        value_chart = '<div class="chart-empty">门槛价或区间数据未取得</div>'
    if position is not None:
        shown = max(0.0, min(position, 100.0))
        position_chart = (
            f'<div class="posbar" data-position="{position:g}"><div class="dot" '
            f'style="left:calc({shown:g}% - {22*shown/100:g}px);"></div></div>'
            f'<div class="poslabels"><span>{pl[0]}</span><span>{pl[2]}</span></div>'
            f'<div class="chart-legend position-legend"><span>黑色圆点：{pl[1]}</span></div>'
            f'<div class="chart-detail">52 周区间位置：{position:g}%'
            f'{"（超出所选区间，图上显示边界）" if position < 0 or position > 100 else ""}</div>'
        )
    else:
        position_chart = '<div class="chart-empty">门槛价或区间数据未取得</div>'
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><style>{CSS}</style></head><body>
<div class="card">
  <div class="header">
    <div class="title">{d["name"]} · {d.get("card_title", "估值综合卡")}</div>
    <div class="code">{d.get("code","")} ｜ {d.get("date","")}</div>
    <div class="row">
      <div class="price">{d["price"]}<span>{d.get("price_unit","")}</span></div>
      <div class="meta">{d.get("mktcap","")}</div>
    </div>
  </div>
  <div class="body">
    {sections_html}
    <div class="sec-title"><div class="bar" style="background:#d64545;"></div>隐含买入价（目标门槛 vs 现价）</div>
    {value_chart}
    <div class="sec-title"><div class="bar" style="background:#555;"></div>52 周位置</div>
    {position_chart}
    <div class="verdict {d.get('verdict_color','gray')}">
      <div class="big">{d.get("verdict","")}</div>
      <div class="sub">{d.get("verdict_sub","")}</div>
    </div>
    <div class="quote">{d.get("quote","")}</div>
    <div class="note">{d.get("note","")}</div>
  </div>
  <div class="footer">{d.get("footer","不构成投资建议")}</div>
</div></body></html>"""


AUDIT_JS = r"""<script>
window.addEventListener('load', async () => {
  await document.fonts.ready;
  const card = document.querySelector('.card').getBoundingClientRect();
  const footer = document.querySelector('.footer').getBoundingClientRect();
  const overflow = [...document.querySelectorAll('.metric,.radar-card,.radar-left,.note,.footer,.quote,.verdict,.header,.labels,.poslabels,.chart-legend')]
    .filter(e => e.scrollWidth > e.clientWidth + 1)
    .map(e => ({element:e.className,scrollWidth:e.scrollWidth,clientWidth:e.clientWidth}));
  const result = {
    content_height:Math.ceil(card.bottom + 24), viewport_height:innerHeight,
    viewport_width:innerWidth, footer_bottom:footer.bottom,
    footer_visible:footer.bottom <= innerHeight && footer.left >= 0 && footer.right <= innerWidth,
    metrics_rendered:document.querySelectorAll('.metric').length,
    radar_rendered:!!document.querySelector('.radar-card'),
    horizontal_overflow:overflow,
    bar_overflow:[...document.querySelectorAll('.posbar .dot,.vbar .tick')].filter(e => {
      const r=e.getBoundingClientRect(),p=e.parentElement.getBoundingClientRect();
      return r.left < p.left-1 || r.right > p.right+1;
    }).length
  };
  const node=document.createElement('pre'); node.id='card-audit'; node.style.display='none';
  node.textContent=JSON.stringify(result); document.body.append(node);
});
</script>"""


def screenshot(data, out_path, scale=2, chrome=None):
    """Measure the real document before capture; fail rather than silently crop."""
    if isinstance(scale, bool) or not isinstance(scale, int) or scale < 1 or scale > 4:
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
    with tempfile.TemporaryDirectory(prefix="valuation-card-") as temporary:
        folder = pathlib.Path(temporary)
        page = folder/"card.html"
        page.write_text(render(data).replace("</body>", AUDIT_JS+"</body>"), encoding="utf-8")
        common = [executable, "--headless=new", "--use-mock-keychain", "--password-store=basic",
                  "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check", "--disable-component-update", "--disable-sync", "--disable-background-networking", "--disable-extensions", f"--force-device-scale-factor={scale}"]

        def render_page(height, mode):
            # Give each headless instance an isolated profile. Chrome can still
            # have background cleanup pending after the last page was measured.
            profile = tempfile.mkdtemp(dir=folder, prefix="profile-")
            return subprocess.run(common + [f"--user-data-dir={profile}",
                                  f"--window-size=750,{height}", "--virtual-time-budget=1500",
                                  mode, page.as_uri()], check=False, capture_output=True, text=True, timeout=40)

        def measure(height):
            result = render_page(height, "--dump-dom")
            match = re.search(r'<pre id="card-audit"[^>]*>(.*?)</pre>', result.stdout, re.DOTALL)
            if result.returncode or not match:
                raise ValueError("无法测量卡片版面: "+result.stderr[-500:])
            return json.loads(html.unescape(match.group(1)))

        first = measure(1600)
        chrome_inset = 1600-first["viewport_height"]
        height = max(400, first["content_height"]+max(0,chrome_inset)+2)
        if height*scale > 30000:
            raise ValueError("卡片过长，请拆分内容；不会截断成品")
        audit = measure(height)
        normalized = normalize_data(data)
        expected = sum(len(section["metrics"]) for section in normalized["sections"])
        if (not audit["footer_visible"] or audit["horizontal_overflow"] or audit["bar_overflow"]
                or audit["metrics_rendered"] != expected
                or (normalized.get("radar") is not None and not audit.get("radar_rendered"))):
            raise ValueError("卡片版面检查失败: "+json.dumps(audit, ensure_ascii=False))
        png = folder/"fresh.png"
        result = render_page(height, f"--screenshot={png}")
        if result.returncode or not png.is_file():
            raise ValueError("截图失败: "+result.stderr[-500:])
        raw = png.read_bytes()
        if raw[:8] != b"\x89PNG\r\n\x1a\n":
            raise ValueError("截图不是有效 PNG")
        width, pixels_high = struct.unpack(">II", raw[16:24])
        if width != 750*scale or pixels_high < math.ceil(audit["content_height"]*scale):
            raise ValueError("截图尺寸不足，拒绝保存裁切图")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(png, out_path)
        audit.update(output=str(out_path), pixel_width=width, pixel_height=pixels_high, scale=scale)
        return audit


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="JSON 数据文件路径")
    ap.add_argument("--out", required=True, help="输出 PNG 路径")
    ap.add_argument("--scale", type=int, default=2, help="像素倍率（默认 2=视网膜）")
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
