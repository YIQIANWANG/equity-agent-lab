"""Command-line entry point shared by DSH and local users."""

import argparse
import sys
from decimal import DecimalException
from pathlib import Path

from .engines import summarize
from .providers import read_series
from .storage import render, save


def main() -> None:
    parser = argparse.ArgumentParser(prog="python3 -m equity_agent_lab")
    commands = parser.add_subparsers(dest="command", required=True)
    summary = commands.add_parser("summarize", help="从标准输入读取 JSON 收盘序列，计算涨跌和回撤")
    summary.add_argument("--save", action="store_true", help="额外保存结果摘要到当前目录的 results/")
    args = parser.parse_args()

    try:
        result = summarize(read_series(sys.stdin))
        if args.save:
            print(f"结果文件 {save(result, Path('results'))}", file=sys.stderr)
        sys.stdout.write(render(result))
    except (OSError, ValueError, DecimalException) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
