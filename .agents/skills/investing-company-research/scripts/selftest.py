#!/usr/bin/env python3
"""investing-company-research 自检（纯离线，约 1 秒）

验证：
  1. frontmatter 与内部引用完整（references / scripts 都在）
  2. financial_rigor.py 的 Decimal 精确计算正常
  3. report_audit.py 子命令可用

用法: python3 selftest.py
退出码 0 = 全通过。
"""
import re
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"  {'✓' if cond else '✗'} {name}" + (f"  {detail}" if detail else ""))


print("investing-company-research 自检")
print()

# ── 1. 结构与引用 ──────────────────────────────
print("[1] 结构与引用")
md = (BASE / "SKILL.md").read_text(encoding="utf-8")
check("SKILL.md 存在且非空", bool(md.strip()), f"{len(md)} 字符")

fm = md.split("---")[1] if md.startswith("---") else ""
check("frontmatter 有 name", "name: investing-company-research" in fm)
check("frontmatter 有中文用途及独立入口", "description:" in fm and "related_skills:" not in fm)

# 两个交付分支均须有本地说明及可用工具。
check("财报精读与公司研究均可独立进入",
      all(x in md for x in ("财报精读", "公司研究", "references/earnings-reading.md",
                            "references/research-framework.md", "references/review.md")))
for folder, suffix in (("references", "md"), ("scripts", "py"), ("tools", "py")):
    paths = set(re.findall(r"(?<![\w./-])" + folder + r"/[\w.-]+\." + suffix, md))
    missing = sorted(path for path in paths if not (BASE / path).is_file())
    check(f"本地 {folder} 引用 {len(paths)} 个", bool(paths) and not missing,
          f"缺 {missing}" if missing else "全部存在")

# 关键文件
for f in ("references/research-framework.md", "references/data-sources.md",
          "scripts/financial_rigor.py", "scripts/report_audit.py"):
    check(f, (BASE / f).exists(),
          f"{(BASE / f).stat().st_size // 1024} KB" if (BASE / f).exists() else "缺失")

# ── 2. financial_rigor ────────────────────────
print()
print("[2] financial_rigor.py")
fr = BASE / "scripts" / "financial_rigor.py"
r = subprocess.run([sys.executable, str(fr), "calc", "--expr", "0.1 + 0.2"],
                   check=False, capture_output=True, text=True, timeout=30)
out = r.stdout + r.stderr
check("Decimal 精确计算", r.returncode == 0 and "0.30" in out, "0.1+0.2 → 0.30")

r = subprocess.run([sys.executable, str(fr), "verify-market-cap",
                    "--price", "480", "--shares", "91.5",
                    "--reported", "43920", "--currency", "HKD"],
                   check=False, capture_output=True, text=True, timeout=30)
check("市值验算", r.returncode == 0 and "验证通过" in (r.stdout + r.stderr))

# ── 3. report_audit ───────────────────────────
print()
print("[3] report_audit.py")
ra = BASE / "scripts" / "report_audit.py"
r = subprocess.run([sys.executable, str(ra), "--help"],
                   check=False, capture_output=True, text=True, timeout=30)
check("--help 可用", r.returncode == 0)
check("extract / verdict 子命令", "extract" in r.stdout and "verdict" in r.stdout)

# ── 汇总 ─────────────────────────────────────
print()
print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
if FAIL:
    print("失败项：" + "、".join(FAIL))
    sys.exit(1)
print("SELFTEST OK")
