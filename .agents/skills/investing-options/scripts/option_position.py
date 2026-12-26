#!/usr/bin/env python3
"""Exact, standard-library expiry P/L and supplied-Delta calculator.

Input numeric fields are JSON numbers, not quoted strings. Output amounts,
prices, quantities and coefficients are exact strings: finite decimals when
possible, otherwise reduced fractions such as "1/3". None denotes an
unbounded endpoint or an unknown Delta, as identified by its surrounding field.
"""
import argparse
import json
import math
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

TOP_REQUIRED = {"underlying", "expiry", "currency", "legs"}
TOP_OPTIONAL = {"stock_quantity", "stock_entry", "fees"}
LEG_REQUIRED = {"type", "strike", "premium", "quantity", "multiplier"}
LEG_OPTIONAL = {"underlying", "expiry", "currency", "delta"}


class PositionSchemaError(ValueError):
    """A position or leg contains an invalid JSON field type."""


def check_keys(value, required, optional, label):
    if not isinstance(value, dict):
        raise PositionSchemaError(label + " 必须是对象")
    missing = required - value.keys()
    extra = value.keys() - required - optional
    if missing:
        raise ValueError(label + " 缺少字段: " + ", ".join(sorted(missing)))
    if extra:
        raise ValueError(label + " 不支持字段: " + ", ".join(sorted(extra)))


def number(value, label, minimum=None, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise PositionSchemaError(label + " 必须是有限 JSON 数字")
    if ((isinstance(value, float) and not math.isfinite(value)) or
            (isinstance(value, Decimal) and not value.is_finite())):
        raise ValueError(label + " 必须是有限数字")
    result = Fraction(str(value))
    if minimum is not None and result < minimum:
        raise ValueError(label + " 不得小于 " + str(minimum))
    if positive and result <= 0:
        raise ValueError(label + " 必须大于 0")
    return result


def exact(value):
    """Serialize a rational without rounding, Infinity, NaN, or Decimal context."""
    if value is None:
        return None
    value = Fraction(value)
    denominator = value.denominator
    twos = fives = 0
    while denominator % 2 == 0:
        denominator //= 2
        twos += 1
    while denominator % 5 == 0:
        denominator //= 5
        fives += 1
    if denominator != 1:
        return str(value.numerator) + "/" + str(value.denominator)
    places = max(twos, fives)
    scaled = abs(value.numerator) * 2 ** (places - twos) * 5 ** (places - fives)
    digits = str(scaled).zfill(places + 1)
    if places:
        digits = (digits[:-places] + "." + digits[-places:]).rstrip("0").rstrip(".")
    return ("-" if value < 0 else "") + digits


def analyze(data):
    """Validate one ordinary same-expiry position and return its exact analysis."""
    check_keys(data, TOP_REQUIRED, TOP_OPTIONAL, "组合")
    for key in ("underlying", "expiry", "currency"):
        if not isinstance(data[key], str) or not data[key].strip():
            raise ValueError(key + " 必须是非空字符串")
    if not isinstance(data["legs"], list):
        raise PositionSchemaError("legs 必须是数组")
    stock = number(data.get("stock_quantity", 0), "stock_quantity")
    if stock != 0 and "stock_entry" not in data:
        raise ValueError("stock_quantity 非零时必须明确输入 stock_entry，不能假定现货成本为 0")
    entry = number(data.get("stock_entry", 0), "stock_entry", minimum=0)
    fees = number(data.get("fees", 0), "fees", minimum=0)
    legs = []
    for index, raw in enumerate(data["legs"], start=1):
        label = "第 " + str(index) + " 条期权腿"
        check_keys(raw, LEG_REQUIRED, LEG_OPTIONAL, label)
        for key in ("underlying", "expiry", "currency"):
            if key in raw and raw[key] != data[key]:
                raise ValueError(label + " 的 " + key + " 与组合不一致")
        if raw["type"] not in ("call", "put"):
            raise ValueError(label + " 的 type 只能为 call 或 put")
        strike = number(raw["strike"], label + ".strike", minimum=0)
        premium = number(raw["premium"], label + ".premium", minimum=0)
        quantity = number(raw["quantity"], label + ".quantity")
        multiplier = number(raw["multiplier"], label + ".multiplier", positive=True)
        delta = None if raw.get("delta") is None else number(raw["delta"], label + ".delta")
        if delta is not None:
            low, high = (0, 1) if raw["type"] == "call" else (-1, 0)
            if not low <= delta <= high:
                raise ValueError(label + ".delta 必须是每份多头 Delta，范围为 " + str((low, high)))
        legs.append({"type": raw["type"], "strike": strike, "premium": premium,
                     "units": quantity * multiplier, "delta": delta})

    outlay = stock * entry + sum((leg["units"] * leg["premium"] for leg in legs), Fraction(0)) + fees

    def pnl(price):
        value = stock * price - outlay
        for leg in legs:
            intrinsic = price - leg["strike"] if leg["type"] == "call" else leg["strike"] - price
            value += leg["units"] * max(intrinsic, 0)
        return value

    knots = sorted({Fraction(0)} | {leg["strike"] for leg in legs})
    values = [pnl(price) for price in knots]
    segments = []
    roots = set()
    zero_intervals = []
    for index, left in enumerate(knots):
        right = knots[index + 1] if index + 1 < len(knots) else None
        slope = stock
        for leg in legs:
            if leg["type"] == "call" and leg["strike"] <= left:
                slope += leg["units"]
            elif leg["type"] == "put" and leg["strike"] > left:
                slope -= leg["units"]
        intercept = values[index] - slope * left
        segments.append({"from": exact(left), "to": exact(right),
                         "slope": exact(slope), "intercept": exact(intercept)})
        if slope:
            root = -intercept / slope
            if root >= left and (right is None or root <= right):
                roots.add(root)
        elif intercept == 0:
            if zero_intervals and zero_intervals[-1][1] == left:
                zero_intervals[-1][1] = right
            else:
                zero_intervals.append([left, right])

    # A continuous piecewise-linear function has finite extrema at a knot,
    # unless the final half-line diverges. No price-grid approximation is used.
    profit_unbounded = slope > 0
    loss_unbounded = slope < 0
    best = None if profit_unbounded else max(values)
    worst = None if loss_unbounded else min(values)
    isolated_roots = [root for root in sorted(roots)
                      if not any(root >= left and (right is None or root <= right)
                                 for left, right in zero_intervals)]

    missing = [i for i, leg in enumerate(legs, start=1) if leg["units"] != 0 and leg["delta"] is None]
    option_delta = None if missing else sum((leg["units"] * leg["delta"] for leg in legs if leg["units"] != 0), Fraction(0))
    delta_result = {
        "status": "missing_delta" if missing else "complete",
        "missing_leg_numbers": missing,
        "option_total": exact(option_delta),
        "current_portfolio_total": None if missing else exact(option_delta + stock),
        "target_stock_quantity": None if missing else exact(-option_delta),
        "stock_trade_quantity": None if missing else exact(-option_delta - stock),
        "note": ("至少一条非零持仓腿缺少 Delta，无法计算完整组合 Delta；未将未知值补为零。" if missing else
                 "按输入的当前每份多头 Delta 计算，忽略零持仓腿；正调仓量为买入，负调仓量为卖出。"),
    }
    return {
        "schema_version": 1,
        "underlying": data["underlying"], "expiry": data["expiry"], "currency": data["currency"],
        "numeric_format": "精确字符串：有限十进制或约分后的分数；不是浮点近似。",
        "units": {
            "price": "currency / 标的份", "premium": "currency / 标的份",
            "quantity": "带买卖符号的合约张数", "multiplier": "标的份 / 张",
            "net_pnl": "组合总金额，单位为 currency", "delta": "等效标的份数",
            "segment_formula": "net_pnl = slope * underlying_price + intercept",
        },
        "assumptions": [
            "同标的、同到期、同币种的普通认购/认沽和现货；仅分析到期标的价格 S >= 0。",
            "忽略利息、分红、提前行权、税费、滑点和保证金现金流；仅扣除输入的 fees 总额一次。",
            "期权权利金按每份标的报价；quantity 为带符号张数，multiplier 必须明确输入。",
            "stock_entry 是现货每份建仓价格；现货数量非零时必须明确输入，无现货时可省略。",
            "允许教学用小数张数；实盘张数、整手、卖空及合约规则需另行核实。",
            "最大盈利/亏损金额均不小于 0；实际最佳/最差净损益见 net_pnl_bounds。",
            "segments 与盈亏平衡区间均包含有限端点；to=null 表示正无穷。",
            "Delta 仅按输入值作当前局部计算，不生成定价、行情或交易建议。",
        ],
        "net_initial_outlay": exact(outlay),
        "scenarios": [{"underlying_price": exact(price), "net_pnl": exact(value)}
                      for price, value in zip(knots, values)],
        "segments": segments,
        "max_profit": {"unbounded": profit_unbounded, "amount": None if profit_unbounded else exact(max(best, 0))},
        "max_loss": {"unbounded": loss_unbounded, "amount": None if loss_unbounded else exact(max(-worst, 0))},
        "net_pnl_bounds": {"minimum": exact(worst), "maximum": exact(best)},
        "break_even": {"points": [exact(root) for root in isolated_roots],
                       "intervals": [{"from": exact(left), "to": exact(right)} for left, right in zero_intervals]},
        "delta": delta_result,
    }


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON 包含重复字段: " + key)
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError("JSON 不允许非有限数字: " + value)


def main(argv=None):
    parser = argparse.ArgumentParser(description="普通期权组合到期净盈亏与输入 Delta 验算（仅标准库）")
    parser.add_argument("--input", required=True, type=Path, help="输入 JSON 文件")
    parser.add_argument("--output", type=Path, help="可选输出 JSON；省略则写到标准输出")
    args = parser.parse_args(argv)
    try:
        if args.output is not None and args.output.resolve() == args.input.resolve():
            raise ValueError("输出路径不得覆盖输入文件")
        data = json.loads(args.input.read_text(encoding="utf-8"), parse_float=Decimal,
                          object_pairs_hook=unique_object, parse_constant=reject_constant)
        output = json.dumps(analyze(data), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        if args.output is None:
            sys.stdout.write(output)
        else:
            args.output.write_text(output, encoding="utf-8")
        return 0
    except (ValueError, OSError, UnicodeError) as error:
        sys.stderr.write(json.dumps({"error": str(error)}, ensure_ascii=False) + "\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
