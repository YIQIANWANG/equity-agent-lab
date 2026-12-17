#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""深度估值卡编排：事实包 → 门禁输入 → 三引擎 → 装配 → 渲染 → 归档。

产物：
  <outdir>/facts.json、<outdir>/inputs/*.json、<outdir>/outputs/*.json、
  <outdir>/audit.json、<outdir>/engine-hashes.json、<png>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
from decimal import Decimal

SKILL = pathlib.Path(__file__).resolve().parents[1]
ENGINES = {
    "dcf": (SKILL / "scripts/dcf_standard.py", SKILL),
    "epv": (SKILL / "scripts/epv_standard.py", SKILL),
    "pen": (SKILL / "scripts/valuation_model.py", SKILL),
}

sys.path.insert(0, str(SKILL / "scripts"))
import build_inputs  # noqa: E402
import merge_card  # noqa: E402
import precheck  # noqa: E402


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def run(cmd, cwd):
    result = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=180)
    if result.returncode:
        raise RuntimeError(f"命令失败：{' '.join(map(str, cmd))}\n{result.stderr[-800:]}")
    return result.stdout


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--facts", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--png", required=True)
    ap.add_argument("--chrome", help="Chrome/Chromium 路径（或 CHROME_BIN）")
    args = ap.parse_args()

    facts_path = pathlib.Path(args.facts).expanduser().resolve()
    outdir = pathlib.Path(args.outdir).expanduser().resolve()
    png = pathlib.Path(args.png).expanduser().resolve()
    (outdir / "inputs").mkdir(parents=True, exist_ok=True)
    (outdir / "outputs").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(facts_path, outdir / "facts.json")

    facts = json.loads(facts_path.read_text(encoding="utf-8"))
    # 第 0 步：适用性前置检查（强制）。penetration_only 拒绝出三引擎卡。
    gate = precheck.evaluate(json.loads(facts_path.read_text(encoding="utf-8"), parse_float=Decimal))
    (outdir / "precheck.json").write_text(json.dumps(gate, ensure_ascii=False, indent=2), encoding="utf-8")
    if gate["verdict"] == "penetration_only":
        print(json.dumps({"verdict": gate["verdict"], "reason": gate["reason"],
                          "checks": gate["checks"]}, ensure_ascii=False, indent=2))
        raise SystemExit("前置检查：penetration_only —— 不出三引擎卡，改走本技能 scripts/quick_card.py 出①穿透速览卡。")
    built = build_inputs.build(facts)
    inputs_dir = outdir / "inputs"
    for name in ("dcf", "epv", "pen", "gate"):
        (inputs_dir / f"{name}.json").write_text(
            json.dumps(built[name], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    outputs_dir = outdir / "outputs"
    run([sys.executable, "-B", str(ENGINES["dcf"][0]), "--data", str(inputs_dir / "dcf.json"),
         "--out", str(outputs_dir / "dcf.json")], ENGINES["dcf"][1])
    run([sys.executable, "-B", str(ENGINES["epv"][0]), "--data", str(inputs_dir / "epv.json"),
         "--out", str(outputs_dir / "epv.json")], ENGINES["epv"][1])
    run([sys.executable, "-B", str(ENGINES["pen"][0]), "--data", str(inputs_dir / "pen.json"),
         "--out", str(outputs_dir / "pen-calc.json"), "--card-out", str(outputs_dir / "pen-card.json")],
        ENGINES["pen"][1])

    load = lambda p: json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
    card = merge_card.build_card(facts, load(outputs_dir / "dcf.json"),
                                 load(outputs_dir / "epv.json"), load(outputs_dir / "pen-calc.json"))
    (outputs_dir / "deep-card.json").write_text(
        json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    render_cmd = [sys.executable, "-B", str(SKILL / "scripts/deep_card.py"),
                  "--data", str(outputs_dir / "deep-card.json"), "--out", str(png)]
    if args.chrome:
        render_cmd += ["--chrome", args.chrome]
    audit = json.loads(run(render_cmd, SKILL))
    (outdir / "audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    hashes = {name: sha256(path) for name, (path, _) in ENGINES.items()}
    hashes["renderer"] = sha256(SKILL / "scripts/deep_card.py")
    (outdir / "engine-hashes.json").write_text(json.dumps(hashes, ensure_ascii=False, indent=2) + "\n",
                                               encoding="utf-8")
    print(json.dumps({
        "png": str(png),
        "card": str(outputs_dir / "deep-card.json"),
        "audit": audit,
        "hashes": hashes,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
