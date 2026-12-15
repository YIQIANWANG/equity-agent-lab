"""Command-line entry point shared by DSH and local users."""

import argparse
import json
import sys
from decimal import DecimalException
from pathlib import Path

from .engines import summarize
from .providers import read_series
from .storage import render, save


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
    args = parser.parse_args()

    try:
        if args.command == "query":
            _query(args)
            return
        result = summarize(read_series(sys.stdin))
        if args.save:
            print(f"结果文件 {save(result, Path('results'))}", file=sys.stderr)
        sys.stdout.write(render(result))
    except (OSError, ValueError, DecimalException) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
