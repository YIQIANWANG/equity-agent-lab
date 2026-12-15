"""Validate one in-memory series at the data access boundary."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path
from typing import TextIO


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 含重复字段，拒绝覆盖")
    return obj


def read_json(path: Path, number=Decimal):
    with path.open(encoding="utf-8") as f:
        return json.load(f, parse_float=number, object_pairs_hook=unique_fields)


@dataclass(frozen=True)
class CloseSeries:
    symbol: str
    source: str
    currency: str
    adjustment: str
    points: tuple[tuple[str, Decimal], ...]

    def fingerprint(self) -> str:
        # Hash normalized inputs, independent of JSON keys, spacing or trailing zeros.
        with localcontext() as context:
            # normalize() otherwise rounds long coefficients to the ambient precision.
            context.prec = max(len(price.as_tuple().digits) for _, price in self.points)
            rows = [(day, str(price.normalize())) for day, price in self.points]
        payload = [self.symbol, self.source, self.currency, self.adjustment, rows]
        return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def read_series(stream: TextIO) -> CloseSeries:
    data = json.load(stream, parse_float=Decimal, parse_int=Decimal, object_pairs_hook=unique_fields)
    fields = {"symbol", "source", "currency", "adjustment", "closes"}
    if not isinstance(data, dict) or set(data) != fields:
        raise ValueError("输入需要且只允许 symbol、source、currency、adjustment、closes")

    for key in ("symbol", "source"):
        if not isinstance(data[key], str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", data[key]):
            raise ValueError(f"{key} 应为简短标识符")
    if not isinstance(data["currency"], str) or not re.fullmatch(r"[A-Z]{3}", data["currency"]):
        raise ValueError("currency 应为三位大写币种代码")
    if data["adjustment"] not in ("none", "forward", "backward"):
        raise ValueError("adjustment 应为 none、forward 或 backward")

    rows = data["closes"]
    if not isinstance(rows, list) or len(rows) < 2:
        raise ValueError("至少需要两个交易日的收盘价")
    points = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError(f"第 {index} 行应包含日期和价格")
        day, price = row
        try:
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError
        except (ValueError, TypeError):
            raise ValueError(f"第 {index} 行日期应为有效的 YYYY-MM-DD") from None
        if points and day <= points[-1][0]:
            raise ValueError("日期必须严格递增，不能重复")
        if not isinstance(price, Decimal) or not price.is_finite() or price <= 0:
            raise ValueError(f"第 {index} 行价格必须是有限正数")
        points.append((day, price))

    return CloseSeries(data["symbol"], data["source"], data["currency"],
                       data["adjustment"], tuple(points))
