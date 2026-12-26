#!/usr/bin/env python3
"""穿透速览卡（单引擎精简卡）渲染器。

用途：investing-valuation 前置检查判 `penetration_only` 的标的，用这张替代三引擎卡，
只呈现①穿透回报一层，把冗余指标、雷达、52 周轴、长说明全部压掉。

与现有卡型的分工：
  - 「速览卡」= 三引擎不适用时的唯一出口（更短、只留判断所需的数）
  - 原快卡线的多指标「快速卡」已于 2026-10-17 退役，本技能不再出那种长卡
  - 计算仍归 本模块的穿透回报 引擎，本脚本只做卡面装配与渲染，不改任何金融数值

用法：
  python3 -B scripts/quick_card.py --data <card.json> --out <png> [--scale 2] [--chrome PATH]
输出一行 JSON 审计（content_height / footer_visible / horizontal_overflow / pixel_*）。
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

TONES = {"ok": "#2f6b4f", "bad": "#c0453f", "warn": "#b98a2f", "flat": "#1c1f23"}
VERDICT = {"green": "#2f6b4f", "red": "#c0453f", "yellow": "#b98a2f", "gray": "#7b8188"}

AUDIT_JS = """
<script>
window.addEventListener('load', () => {
  const w = 750;
  const doc = document.documentElement;
  const body = document.body;
  let barOverflow = 0;
  document.querySelectorAll('.row,.four,.head,.why,.foot').forEach(el => {
    if (el.scrollWidth - el.clientWidth > 1) barOverflow += 1;
  });
  const result = {
    content_height: Math.ceil((document.querySelector('.card').getBoundingClientRect().bottom || 0) + window.scrollY),
    viewport_height: window.innerHeight,
    viewport_width: body.scrollWidth,
    footer_visible: (() => {
      const f = document.querySelector('.foot');
      if (!f) return false;
      const r = f.getBoundingClientRect();
      return r.bottom <= window.innerHeight + 1 && r.height > 0;
    })(),
    horizontal_overflow: body.scrollWidth > w + 1 ? [body.scrollWidth] : [],
    bar_overflow: barOverflow,
    rows_rendered: document.querySelectorAll('.row').length,
    basics_rendered: document.querySelectorAll('.box').length
  };
  const node = document.createElement('pre');
  node.id = 'card-audit';
  node.style.display = 'none';
  node.textContent = JSON.stringify(result);
  document.body.append(node);
});
</script>
"""

CSS = """
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{width:750px;background:#ffffff;color:#1c1f23;
  font-family:-apple-system,"PingFang SC","Helvetica Neue","Microsoft YaHei",sans-serif;
  -webkit-font-smoothing:antialiased}
.card{padding:30px 34px 24px}
.head{border-bottom:1px solid #e3e5e8;padding-bottom:16px}
.name{font-size:30px;font-weight:700;letter-spacing:.01em;display:inline-block}
.code{font-size:14px;color:#6b7280;margin-left:10px;font-family:"SF Mono",Menlo,monospace}
.meta{font-size:13px;color:#6b7280;margin-top:9px;line-height:1.6}
.four{display:grid;grid-template-columns:repeat(4,1fr);gap:11px;margin:20px 0 6px}
.box{border:1px solid #e3e5e8;border-radius:11px;padding:12px 10px 11px;text-align:center}
.box .k{font-size:12px;color:#6b7280}
.box .v{font-size:25px;font-weight:700;margin:5px 0 2px;font-family:"SF Mono",Menlo,monospace}
.box .n{font-size:10.5px;color:#9aa0a6;line-height:1.35}
.rows{margin-top:16px}
.row{display:flex;justify-content:space-between;align-items:baseline;
  padding:13px 0;border-bottom:1px dashed #e8eaed}
.row:last-child{border-bottom:none}
.row .k{font-size:15px;color:#3d4349}
.row .v{font-size:19px;font-weight:700;font-family:"SF Mono",Menlo,monospace;white-space:nowrap}
.row.big{padding:17px 0}
.row.big .k{font-size:16px;font-weight:600;color:#1c1f23}
.row.big .v{font-size:30px}
.why{margin-top:16px;padding:14px 16px;border-radius:11px;background:#faf7ef;
  border:1px solid #eadfc4;font-size:12.5px;line-height:1.75;color:#6b5a35}
.why b{color:#4a3d22;display:block;margin-bottom:3px;font-size:12.5px}
.verdict{margin-top:18px;display:flex;align-items:center;gap:9px}
.dot{width:11px;height:11px;border-radius:50%;flex:none}
.verdict span{font-size:17px;font-weight:700}
.foot{margin-top:18px;padding-top:14px;border-top:1px solid #e3e5e8;
  font-size:10.5px;color:#a2a7ac;line-height:1.65}
"""


class CardSchemaError(ValueError):
    """The submitted JSON contains a field of the wrong kind for this card."""


def esc(value):
    return html.escape(str(value), quote=True)


def need(data, key):
    if not isinstance(data, dict) or key not in data:
        raise ValueError(f"缺少字段 {key}")
    return data[key]


def check_color(value, where):
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError(f"{where} 必须为 #RRGGBB")
    return value


def normalize(data):
    if not isinstance(data, dict):
        raise CardSchemaError("卡面数据必须是 JSON 对象")
    need(data, "name")
    for key in ("name", "code", "date", "price", "mktcap", "footer", "verdict"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise ValueError(f"{key} 必须为非空文字")
    basics = need(data, "basics")
    if not isinstance(basics, list) or len(basics) != 4:
        raise ValueError("basics 必须是 4 项（PE／PB／ROA／周期）")
    for item in basics:
        if not isinstance(item.get("label"), str) or not isinstance(item.get("value"), str):
            raise CardSchemaError("basics 每项需要 label 与 value 文字")
    core = need(data, "core")
    if not isinstance(core, list) or not 3 <= len(core) <= 6:
        raise ValueError("core 需要 3–6 行")
    for item in core:
        if not isinstance(item.get("label"), str) or not isinstance(item.get("value"), str):
            raise CardSchemaError("core 每项需要 label 与 value 文字")
        if item.get("tone") is not None and item["tone"] not in TONES:
            raise ValueError(f"core.tone 只可 {sorted(TONES)}")
    quality = data.get("quality")
    if quality is not None:
        for key in ("label", "value"):
            if not isinstance(quality.get(key), str):
                raise CardSchemaError("quality 需要 label 与 value 文字")
        if quality.get("tone") is not None and quality["tone"] not in TONES:
            raise ValueError(f"quality.tone 只可 {sorted(TONES)}")
    if data.get("verdict_color") is not None and data["verdict_color"] not in VERDICT:
        raise ValueError(f"verdict_color 只可 {sorted(VERDICT)}")
    why = data.get("why")
    if why is not None and not isinstance(why, str):
        raise ValueError("why 必须为文字")
    return data


def render(data):
    d = normalize(data)
    unit = esc(d.get("amount_unit", ""))
    meta = esc(d["date"]) + f" ｜ 现价 {esc(d['price'])} {esc(d.get('price_unit',''))}".rstrip()
    meta += f" ｜ 整体市值 {esc(d['mktcap'])} {unit}"

    boxes = "".join(
        f'<div class="box"><div class="k">{esc(b["label"])}</div>'
        f'<div class="v">{esc(b["value"])}</div>'
        f'<div class="n">{esc(b.get("note", ""))}</div></div>'
        for b in d["basics"]
    )

    rows = []
    for item in d["core"]:
        color = TONES[item.get("tone", "flat")]
        cls = "row big" if item.get("big") else "row"
        rows.append(
            f'<div class="{cls}"><div class="k">{esc(item["label"])}</div>'
            f'<div class="v" style="color:{color}">{esc(item["value"])}</div></div>'
        )
    quality = d.get("quality")
    if quality:
        rows.append(
            f'<div class="row"><div class="k">{esc(quality["label"])}</div>'
            f'<div class="v" style="color:{TONES[quality.get("tone","flat")]}">{esc(quality["value"])}</div></div>'
        )

    why_html = ""
    if d.get("why"):
        title = esc(d.get("why_title", "为什么只给这一层"))
        why_html = f'<div class="why"><b>{title}</b>{esc(d["why"])}</div>'

    vcolor = VERDICT[d.get("verdict_color", "gray")]
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<style>{CSS}</style></head><body>
<div class="card">
  <div class="head">
    <div class="name">{esc(d['name'])}</div><div class="code">{esc(d['code'])}</div>
    <div class="meta">{meta}</div>
  </div>
  <div class="four">{boxes}</div>
  <div class="rows">{''.join(rows)}</div>
  {why_html}
  <div class="verdict"><div class="dot" style="background:{vcolor}"></div>
    <span style="color:{vcolor}">{esc(d['verdict'])}</span></div>
  <div class="foot">{esc(d['footer'])}</div>
</div>
</body></html>"""


def screenshot(data, out_path, scale=2, chrome=None):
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
    with tempfile.TemporaryDirectory(prefix="quick-card-") as temporary:
        folder = pathlib.Path(temporary)
        page = folder / "card.html"
        page.write_text(render(data).replace("</body>", AUDIT_JS + "</body>"), encoding="utf-8")
        common = [executable, "--headless=new", "--use-mock-keychain", "--password-store=basic",
                  "--disable-gpu", "--hide-scrollbars",
                  "--no-first-run", "--no-default-browser-check",
                  f"--user-data-dir={folder/'profile'}", "--disable-background-networking",
                  "--disable-extensions", f"--force-device-scale-factor={scale}"]

        def measure(height):
            result = subprocess.run(common + [f"--window-size=750,{height}", "--virtual-time-budget=1500",
                                              "--dump-dom", page.as_uri()],
                                    check=False, capture_output=True, text=True, timeout=40)
            match = re.search(r'<pre id="card-audit"[^>]*>(.*?)</pre>', result.stdout, re.DOTALL)
            if result.returncode or not match:
                raise ValueError("无法测量卡片版面: " + result.stderr[-500:])
            return json.loads(html.unescape(match.group(1)))

        first = measure(1200)
        chrome_inset = 1200 - first["viewport_height"]
        height = max(400, first["content_height"] + max(0, chrome_inset) + 2)
        if height * scale > 30000:
            raise ValueError("卡片过长，请拆分内容；不会截断成品")
        audit = measure(height)
        expected_rows = len(data["core"]) + (1 if data.get("quality") else 0)
        if (not audit["footer_visible"] or audit["horizontal_overflow"] or audit["bar_overflow"]
                or audit["rows_rendered"] != expected_rows or audit["basics_rendered"] != 4):
            raise ValueError("卡片版面检查失败: " + json.dumps(audit, ensure_ascii=False))
        png = folder / "fresh.png"
        result = subprocess.run(common + [f"--window-size=750,{height}", "--virtual-time-budget=1500",
                                          f"--screenshot={png}", page.as_uri()],
                                check=False, capture_output=True, text=True, timeout=40)
        if result.returncode or not png.is_file():
            raise ValueError("截图失败: " + result.stderr[-500:])
        raw = png.read_bytes()
        if raw[:8] != b"\x89PNG\r\n\x1a\n":
            raise ValueError("截图不是有效 PNG")
        width, pixels_high = struct.unpack(">II", raw[16:24])
        if width != 750 * scale or pixels_high < math.ceil(audit["content_height"] * scale):
            raise ValueError("截图尺寸不足，拒绝保存裁切图")
        # 裁掉底部浏览器补的空白：只留固定边距，不裁任何内容
        from PIL import Image
        image = Image.open(png).convert("RGB")
        px = image.load()
        last_row = pixels_high - 1
        for y in range(pixels_high - 1, -1, -1):
            if any(px[x, y] != (255, 255, 255) for x in range(0, width, 7)):
                last_row = y
                break
        margin = 32 * scale
        cropped_h = min(pixels_high, last_row + 1 + margin)
        if cropped_h < pixels_high:
            image.crop((0, 0, width, cropped_h)).save(png)
            pixels_high = cropped_h
        audit["visible_bottom_px"] = last_row + 1
        out_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(png, out_path)
        audit.update(output=str(out_path), pixel_width=width, pixel_height=pixels_high, scale=scale)
        return audit


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="卡面 JSON 路径")
    ap.add_argument("--out", required=True, help="输出 PNG 路径")
    ap.add_argument("--scale", type=int, default=2, help="像素倍率（默认 2）")
    ap.add_argument("--chrome", help="Chrome/Chromium 可执行文件（或 CHROME_BIN）")
    args = ap.parse_args()
    try:
        data = json.loads(pathlib.Path(args.data).read_text(encoding="utf-8"))
        audit = screenshot(data, args.out, args.scale, args.chrome)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"出卡失败: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(audit, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
