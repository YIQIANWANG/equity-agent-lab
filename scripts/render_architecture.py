"""Build the README diagram from docs/architecture.json using Python and local Chrome."""
import argparse
import json
import os
import re
import subprocess
import sys
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
DEFS = '''  <defs>
    <style>
      text { font-family: "PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif; fill:#262932; font-size:21px; text-anchor:middle; }
      .heading { font-size:38px; font-weight:650; text-anchor:start; }
      .section { font-size:24px; font-weight:650; text-anchor:start; }
      .section tspan { fill:#646671; }
      .group { font-size:25px; font-weight:650; text-anchor:start; }
      .label { font-size:23px; font-weight:600; }
      .sub { font-size:19px; fill:#565c68; }
      .right { text-anchor:end; }
      .purple { fill:#635583; }
      .caption { font-size:21px; font-weight:600; text-anchor:start; fill:#635583; }
      .entry { fill:#e3f1ee; stroke:#bfd8d3; stroke-width:1.6; }
      .api { fill:#e7eef7; }
      .core { fill:#ede9f6; stroke:#c4bdd8; stroke-width:1.6; }
      .data { fill:#f7ead9; }
      .node { fill:#fff; }
      .arrow { fill:none; stroke:#838792; stroke-width:1.8; stroke-linejoin:round; marker-end:url(#head); }
      .route { font-size:18px; fill:#555b67; }
    </style>
    <marker id="head" viewBox="0 0 12 12" refX="10" refY="6" markerWidth="12" markerHeight="12" markerUnits="userSpaceOnUse" orient="auto">
      <path d="M2 1 10 6 2 11" fill="none" stroke="#838792" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
    </marker>
  </defs>'''


def edge_path(edge, boxes):
    """Anchor each arrow to the boundaries of its declared nodes."""
    left, top, right, bottom = boxes[edge["from"]]
    x1, y1, x2, y2 = boxes[edge["to"]]
    if "x" in edge:
        x = edge["x"]
        if max(left, x1) < x < min(right, x2):
            if bottom < y1:
                return f"M{x} {bottom + 1} V{y1 - 1}"
            if y2 < top:
                return f"M{x} {top - 1} V{y2 + 1}"
    elif "y" in edge:
        y = edge["y"]
        if max(top, y1) < y < min(bottom, y2):
            if left > x2:
                return f"M{left} {y} H{x2 + 1}"
            if right < x1:
                return f"M{right} {y} H{x1 - 1}"
    else:
        start, bend, end = edge["via"]
        if top < start < bottom and 0 < bend < min(left, x1) and y1 < end < y2:
            return f"M{left - 1} {start} H{bend} V{end} H{x1 - 1}"
        if top < start < bottom and right < bend < x1 and y1 < end < y2:
            return f"M{right + 1} {start} H{bend} V{end} H{x1 - 1}"
    raise ValueError(f"连线与节点不相交或方向错误：{edge['name']}")


def render(data):
    title = escape(data["title"])
    out = [('<svg xmlns="http://www.w3.org/2000/svg" width="1680" height="1144" viewBox="0 0 1680 1144" '
            'role="img" aria-labelledby="title desc" lang="zh-CN">'),
           f'  <title id="title">{title}</title>', f'  <desc id="desc">{escape(data["description"])}</desc>',
           DEFS, '  <rect width="1680" height="1144" fill="#fbfaf7"/>',
           '  <g id="heading">', f'    <text class="heading" x="52" y="65">{title}</text>',
           '    <path d="M52 87 H563" fill="none" stroke="#a5a6aa" stroke-width="1.6"/>',
           f'    <text class="sub right" x="1628" y="61">{escape(data["subtitle"])}</text>', '  </g>']
    ids = {"connections", "heading", "head", "title", "desc"}
    boxes = {}

    def group(item, indent):
        key = item["id"]
        if not re.fullmatch("[a-z][a-z0-9-]*", key) or key in ids:
            raise ValueError(f"节点标识重复或无效：{key}")
        ids.add(key)
        out.append(' ' * indent + f'<g id="{key}">')

    def text(cls, x, y, value, indent=6):
        if type(x) is not int or type(y) is not int:
            raise ValueError("文字坐标必须为整数")
        out.append(' ' * indent + f'<text class="{cls}" x="{x}" y="{y}">{escape(value)}</text>')

    for number, layer in enumerate(data["layers"], 1):
        style, y, h = layer["style"], layer["y"], layer["height"]
        if style not in ("entry", "api", "core", "data"):
            raise ValueError("未知的分层样式")
        out.append("")
        group(layer, 2)
        out.append(f'    <text class="section" x="52" y="{y - 22}"><tspan>{number:02}</tspan>'
                   f'　{escape(layer["name"])}</text>')
        for panel in layer["nodes"]:
            group(panel, 4)
            x, width = panel["x"], panel["width"]
            boxes[panel["id"]] = (x, y, x + width, y + h)
            radius = 13 if style == "entry" else 16
            out.append(f'      <rect class="{style}" x="{x}" y="{y}" width="{width}" height="{h}" rx="{radius}"/>')
            if style == "entry":
                center = x + width // 2
                text("label", center, y + 37, panel["name"])
                if len(panel["notes"]) == 2:
                    text("sub", center - 220, y + 69, panel["notes"][0])
                    out.append(f'      <path d="M{center} {y+50} v22" stroke="#adcbc5" stroke-width="1.5"/>')
                    text("sub", center + 220, y + 69, panel["notes"][1])
                else:
                    note, = panel["notes"]
                    text("sub", center, y + 69, note)
            else:
                text("group", x + 22, y + 42, panel["name"])
                note_style = "sub right purple" if style == "core" else "sub right"
                text(note_style, x + width - 22, y + 41, panel["note"])
                for row in panel["rows"]:
                    top, height = y + row["top"], row["height"]
                    if "name" in row:
                        text("caption", x + 22, top - 20, row["name"])
                        text(note_style, x + width - 22, top - 20, row["note"])
                    count = len(row["cards"])
                    if not count or row["top"] < 0 or height <= 0 or top + height > y + h:
                        raise ValueError(f"卡片行为空或越界：{panel['id']}")
                    step = (width - 20) // count
                    for i, (name, note) in enumerate(row["cards"]):
                        left = x + 18 + i * step
                        cx, cy = left + (step - 16) // 2, top + height // 2
                        out.append('      <g>')
                        out.append(f'        <rect class="node" x="{left}" y="{top}" width="{step-16}" '
                                   f'height="{height}" rx="10"/>')
                        text("label", cx, cy - 8, name, 8)
                        text("sub", cx, cy + 24, note, 8)
                        out.append('      </g>')
            out.append('    </g>')
        out.append('  </g>')

    out.extend(['', '  <g id="connections">'])
    for edge in data["edges"]:
        path = edge_path(edge, boxes)
        out.append(f'    <path class="arrow" d="{path}"><title>{escape(edge["name"])}</title></path>')
        if "label" in edge:
            x, y = edge["label"]
            if "via" in edge:
                out.append(f'    <rect x="{x-50}" y="{y-23}" width="100" height="32" fill="#fbfaf7"/>')
            text("route right" if edge.get("right") else "route", x, y, edge["name"], 4)
    return "\n".join(out + ["  </g>", "</svg>", ""])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="检查 JSON 和已生成的图是否一致，不改动文档")
    args = parser.parse_args()
    browser = os.environ.get("CHROME") or CHROME
    if sys.platform == "darwin":
        import pwd
        if (Path.home().resolve() != Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
                and Path(browser).resolve().name not in {"headless_shell", "chrome-headless-shell"}):
            raise SystemExit("临时 HOME 不能启动系统浏览器。请用 CHROME 指定 Chromium Headless Shell。")
    data = json.loads((DOCS / "architecture.json").read_text(encoding="utf-8"))
    svg = render(data).encode("utf-8")
    scratch = ROOT / "tmp"
    if scratch.is_symlink():
        raise ValueError("项目 tmp 不能是软链接")
    scratch.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(prefix="architecture-", dir=scratch) as folder:
        root = Path(folder).resolve()
        source, image = root / "diagram.svg", root / "diagram.png"
        source.write_bytes(svg)
        subprocess.run([browser, "--headless", "--use-mock-keychain", "--password-store=basic",
                        "--disable-gpu", "--disable-extensions",
                        "--disable-background-networking", f"--user-data-dir={root / 'profile'}",
                        "--window-size=1680,1144", "--force-device-scale-factor=1.5",
                        f"--screenshot={image}", source.as_uri()], check=True, timeout=45, capture_output=True)
        png = image.read_bytes()
    for path, content in ((DOCS / "architecture.svg", svg), (DOCS / "architecture.png", png)):
        if args.check:
            if not path.exists() or path.read_bytes() != content:
                raise SystemExit(f"{path.name} 与本机生成结果不同，请核对数据、字体及 Chrome 版本")
        else:
            path.write_bytes(content)
    print("架构图校验通过" if args.check else "已生成 docs/architecture.svg 和 docs/architecture.png")


if __name__ == "__main__":
    main()
