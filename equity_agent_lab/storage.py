"""Serialize only final metrics and the identifiers needed to verify them."""

import json
from dataclasses import asdict
from pathlib import Path

from .engines import PriceSummary


def render(summary: PriceSummary) -> str:
    return json.dumps(asdict(summary), indent=2, allow_nan=False) + "\n"


def save(summary: PriceSummary, directory: Path) -> Path:
    text = render(summary)
    if directory.is_symlink():
        raise ValueError("结果目录不能是软链接")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{summary.method}-{summary.input_sha256}.json"
    try:
        with path.open("x", encoding="utf-8") as output:
            output.write(text)
    except FileExistsError:
        if path.is_symlink() or path.read_text(encoding="utf-8") != text:
            raise FileExistsError(f"已有结果不一致，已保留原文件 {path}") from None
    return path
