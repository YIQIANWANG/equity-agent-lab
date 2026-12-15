"""Serialize only final metrics and the identifiers needed to verify them."""

import json
import re
from dataclasses import asdict
from pathlib import Path

from .engines import PriceSummary


def render(summary: PriceSummary) -> str:
    return json.dumps(asdict(summary), indent=2, allow_nan=False) + "\n"


def save(summary: PriceSummary, directory: Path) -> Path:
    return _write(directory, summary.method, summary.input_sha256, render(summary))


def save_backtest(result: dict, directory: Path) -> Path:
    # Never persist the input series or the day-by-day mark-to-market curve.
    fields = ("method", "symbol", "currency", "source", "start", "end", "strategy",
              "input_sha256", "run_sha256", "suspended_dates", "warnings", "metrics",
              "pending", "orders")
    text = json.dumps({k: result[k] for k in fields}, indent=2, ensure_ascii=False, allow_nan=False)
    return _write(directory, result["method"], result["run_sha256"], text + "\n")


def save_research(result: dict, directory: Path) -> Path:
    # The live ranking may contain raw financial fields. Persist rank and symbol only.
    selection = result.get("selection", result)
    ranking = [{"rank": row["rank"], "symbol": row["symbol"]} for row in selection["ranking"]]
    summary = {**selection, "ranking": ranking}
    if "selection" in result:
        summary = {**result, "selection": summary}
    text = json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return _write(directory, result["method"], result["run_sha256"], text + "\n")


def save_analysis(result: dict, directory: Path) -> Path:
    # analyze assembles the report from derived metrics and source locators only.
    text = json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return _write(directory, result["method"], result["run_sha256"], text + "\n")


def _write(directory: Path, method: str, digest: str, text: str) -> Path:
    if not re.fullmatch(r"[a-z0-9-]+", method) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("结果类型或指纹无效")
    if directory.is_symlink():
        raise ValueError("结果目录不能是软链接")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{method}-{digest}.json"
    try:
        with path.open("x", encoding="utf-8") as output:
            output.write(text)
    except FileExistsError:
        if path.is_symlink() or path.read_text(encoding="utf-8") != text:
            raise FileExistsError(f"已有结果不一致，已保留原文件 {path}") from None
    return path
