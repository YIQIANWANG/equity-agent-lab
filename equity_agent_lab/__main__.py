"""Command-line entry point shared by DSH and local users."""

import argparse
import json
import sys
from decimal import Decimal, DecimalException
from pathlib import Path

from .engines import summarize
from .providers import read_series
from .storage import render, save, save_backtest


def _unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 含重复字段，拒绝覆盖")
    return obj


def _backtest(args):
    from .backtest import parse_strategy, run_backtest

    with args.strategy.open(encoding="utf-8") as f:
        strategy = parse_strategy(json.load(f, parse_float=Decimal, object_pairs_hook=_unique_fields))
    if args.stdin:
        if args.start or args.end:
            raise ValueError("--stdin 使用输入中的日线区间，不接受 --start 或 --end")
        history = json.load(sys.stdin, parse_float=Decimal, object_pairs_hook=_unique_fields)
    else:
        from .market import get_history
        if not args.start or not args.end:
            raise ValueError("--symbol 必须配合 --start 和 --end 使用")
        history = get_history(args.symbol, args.start, args.end, adjustment="none")
    result = run_backtest(strategy, history, suspended_dates=args.suspended)
    if args.save:
        print(f"结果文件 {save_backtest(result, Path('results'))}", file=sys.stderr)
    if not args.details:
        result.pop("orders")
        result.pop("equity_curve")
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


def _add_backtest(commands):
    cmd = commands.add_parser("backtest", help="运行单标的日线策略，按下一交易日开盘模拟成交")
    cmd.add_argument("--strategy", type=Path, required=True, help="版本化策略 JSON 路径")
    source = cmd.add_mutually_exclusive_group(required=True)
    source.add_argument("--stdin", action="store_true", help="从标准输入读 query history 的完整 JSON")
    source.add_argument("--symbol", help="用 M1 获取指定沪深 A 股的不复权日线")
    cmd.add_argument("--start", metavar="YYYY-MM-DD")
    cmd.add_argument("--end", metavar="YYYY-MM-DD")
    cmd.add_argument("--suspended", metavar="YYYY-MM-DD", action="append", default=[],
                     help="经独立确认的缺失停牌日，可多次指定")
    cmd.add_argument("--details", action="store_true", help="额外输出逐笔委托和每日账户")
    cmd.add_argument("--save", action="store_true", help="保存实验摘要、策略和委托明细")


def _query(args) -> None:
    from .market import get_announcements, get_financials, get_history, get_quote

    if args.kind == "quote":
        result = get_quote(args.symbol)
    elif args.kind == "financials":
        result = get_financials(args.symbol, args.period, args.as_of)
    elif args.kind == "announcements":
        result = get_announcements(args.symbol, args.start, args.end, args.keyword)
    else:
        result = get_history(args.symbol, args.start, args.end, args.adjustment)
        if args.format == "series":
            if result["missing_dates"] or len(result["data"]) < 2:
                raise ValueError("日线存在缺口或不足两行，拒绝输出计算序列，请用默认 JSON 核对")
            for warning in result["warnings"]:
                print(warning, file=sys.stderr)
            result = {
                "symbol": result["symbol"], "source": result["source"],
                "currency": result["currency"], "adjustment": result["adjustment"],
                "closes": [[row["date"], row["close"]] for row in result["data"]],
            }
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


def _add_queries(commands) -> None:
    query = commands.add_parser("query", help="按需查询沪深 A 股并输出 JSON，不保存原始数据")
    kinds = query.add_subparsers(dest="kind", required=True)
    for kind, help_text in (
        ("quote", "双源快照与交易状态"), ("history", "已收盘的日线"),
        ("financials", "单期财务摘要"), ("announcements", "公告索引及原件链接"),
    ):
        command = kinds.add_parser(kind, help=help_text)
        command.add_argument("symbol", help="例如 600519、sh600519 或 600519.SH")
        if kind in ("history", "announcements"):
            command.add_argument("--start", required=True, metavar="YYYY-MM-DD")
            command.add_argument("--end", required=True, metavar="YYYY-MM-DD")
        if kind == "history":
            command.add_argument("--adjustment", choices=("none", "forward", "backward"), default="none")
            command.add_argument("--format", choices=("json", "series"), default="json",
                                 help="series 仅供管道传给 summarize，遇到缺行停止")
        elif kind == "financials":
            command.add_argument("--period", required=True, metavar="YYYY-MM-DD", help="报告期末")
            command.add_argument("--as-of", metavar="YYYY-MM-DD", help="资料截止日，默认上海本地今天")
        elif kind == "announcements":
            command.add_argument("--keyword", default="", help="公告标题关键词")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python3 -m equity_agent_lab")
    commands = parser.add_subparsers(dest="command", required=True)
    summary = commands.add_parser("summarize", help="从标准输入读取 JSON 收盘序列，计算涨跌和回撤")
    summary.add_argument("--save", action="store_true", help="额外保存结果摘要到当前目录的 results/")
    _add_queries(commands)
    _add_backtest(commands)
    args = parser.parse_args()

    try:
        if args.command == "query":
            _query(args)
            return
        if args.command == "backtest":
            _backtest(args)
            return
        result = summarize(read_series(sys.stdin))
        if args.save:
            print(f"结果文件 {save(result, Path('results'))}", file=sys.stderr)
        sys.stdout.write(render(result))
    except (OSError, ValueError, DecimalException) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
