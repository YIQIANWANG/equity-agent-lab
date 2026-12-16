"""Command-line entry point shared by DSH and local users."""

import argparse
import json
import sys
from decimal import Decimal, DecimalException
from pathlib import Path

from .engines import summarize
from .providers import read_json, read_series, unique_fields
from .storage import render, save, save_analysis, save_backtest, save_research


def _read_json(path, number=Decimal):
    if path == Path("-"):
        return json.load(sys.stdin, parse_float=number, object_pairs_hook=unique_fields)
    return read_json(path, number)


def _backtest(args):
    from .backtest import parse_strategy, run_backtest

    strategy = parse_strategy(_read_json(args.strategy))
    if args.stdin:
        if args.start or args.end:
            raise ValueError("--stdin 使用输入中的日线区间，不接受 --start 或 --end")
        history = _read_json(Path("-"))
    else:
        from .strategy_inputs import online_history
        if not args.start or not args.end:
            raise ValueError("--symbol 必须配合 --start 和 --end 使用")
        history = online_history(strategy, args.symbol, args.start, args.end, adjustment="none")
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
    source.add_argument("--stdin", action="store_true", help="读取完整日线 JSON，启用市场过滤时须附 benchmark 指数")
    source.add_argument("--symbol", help="用 M1 获取指定沪深 A 股的不复权日线")
    cmd.add_argument("--start", metavar="YYYY-MM-DD")
    cmd.add_argument("--end", metavar="YYYY-MM-DD")
    cmd.add_argument("--suspended", metavar="YYYY-MM-DD", action="append", default=[],
                     help="经独立确认的缺失停牌日，可多次指定")
    cmd.add_argument("--details", action="store_true", help="额外输出逐笔委托和每日账户")
    cmd.add_argument("--save", action="store_true", help="保存实验摘要、策略和委托明细")


def _research(args):
    from .research import screen, validate

    plan = _read_json(args.plan)
    data = None
    if args.stdin:
        data = _read_json(Path("-"))
        if not isinstance(data, dict):
            raise ValueError("离线输入须为包含交易日历和历史数据的 JSON 对象")
    if args.command == "screen":
        result = screen(plan, data)
    else:
        result = validate(plan, [_read_json(path) for path in args.strategy],
                          train_end=args.train_end, end=args.end, benchmark=args.benchmark, data=data)
    if args.save:
        print(f"结果文件 {save_research(result, Path('results'))}", file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


def _add_research(commands):
    def command(name, description):
        cmd = commands.add_parser(name, help=description)
        cmd.add_argument("--plan", type=Path, required=True, help="历史股票池和因子规则 JSON")
        source = cmd.add_mutually_exclusive_group(required=True)
        source.add_argument("--stdin", action="store_true", help="从标准输入读离线研究数据")
        source.add_argument("--online", action="store_true", help="按需查询公开数据")
        cmd.add_argument("--save", action="store_true", help="仅保存实验配置、来源指纹和结果摘要")
        return cmd

    command("screen", "按指定日期筛选股票并按因子排序")
    cmd = command("validate", "在样本内选择策略，用样本外区间比较组合与基准")
    cmd.add_argument("--strategy", type=Path, action="append", required=True, help="候选策略 JSON，可重复")
    cmd.add_argument("--train-end", required=True, metavar="YYYY-MM-DD", help="样本内最后一个交易日")
    cmd.add_argument("--end", required=True, metavar="YYYY-MM-DD", help="样本外最后一个交易日")
    cmd.add_argument("--benchmark", default="000300.SH", help="价格指数代码，默认 000300.SH")


def _analyze(args):
    from .analysis import analyze

    if (args.selection, args.brief, args.data).count(Path("-")) > 1:
        raise ValueError("标准输入只能提供选股结果、研究配置或离线数据中的一项")

    # Preserve M3 JSON number types for the existing screen fingerprint.
    selection = _read_json(args.selection, float)
    brief = _read_json(args.brief)
    data = None
    if not args.online:
        data = _read_json(args.data)
        if not isinstance(data, dict):
            raise ValueError("离线研究数据须为 JSON 对象")
    result = analyze(selection, brief, data=data)
    if args.save:
        print(f"结果文件 {save_analysis(result, Path('results'))}", file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


def _add_analysis(commands):
    cmd = commands.add_parser("analyze", help="对选股结果做财报、行业、公告和估值联合研究")
    cmd.add_argument("--selection", type=Path, required=True, help="screen 或 validate 结果，- 表示管道输入")
    cmd.add_argument("--brief", type=Path, required=True, help="研究配置 JSON，- 表示管道输入")
    source = cmd.add_mutually_exclusive_group(required=True)
    source.add_argument("--data", type=Path, help="离线财报与公告索引 JSON，- 表示管道输入")
    source.add_argument("--online", action="store_true", help="按研究日期从 M1 查询财报及公告")
    cmd.add_argument("--save", action="store_true", help="保存联合研究摘要及证据定位")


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


def _add_periodic(commands):
    run = commands.add_parser("run", help="按 JSON 任务配置运行一次研究")
    run.add_argument("--job", type=Path, required=True)
    run.add_argument("--save", action="store_true", help="保存手动研究同款结果或失败摘要")

    schedule = commands.add_parser("schedule", help="预览或显式管理 macOS 用户级定时任务")
    schedule.add_argument("action", choices=("preview", "enable", "status", "disable"))
    schedule.add_argument("--job", type=Path, required=True)
    schedule.add_argument("--at", metavar="HH:MM", help="本机时间，启用和预览时必填")
    schedule.add_argument("--weekday", type=int, choices=range(1, 8), help="周一至周日为 1 至 7，默认每天")
    schedule.add_argument("--save", action="store_true", help="允许定时任务保存研究结果或失败摘要")

    history = commands.add_parser("history", help="列出历史记录，或按指纹回看一条记录")
    history.add_argument("id", nargs="?", help="完整指纹或至少 8 位的唯一前缀")
    history.add_argument("--method", help="只列出某种结果，如 screen-v1 或 failure-v1")
    history.add_argument("--limit", type=int, help="列出的最近结果数，默认 20")
    compare = commands.add_parser("compare", help="按指纹比较两条同类研究记录")
    compare.add_argument("before")
    compare.add_argument("after")


def _periodic(args):
    from .periodic import compare_records, list_records, read_record, run_job, schedule
    from .periodic.history import record_id

    if args.command == "run":
        result = run_job(args.job, directory=Path("results") if args.save else None)
        if args.save:
            print(f"结果文件 results/{result['method']}-{record_id(result)}.json", file=sys.stderr)
    elif args.command == "schedule":
        result = schedule(args.action, args.job, at=args.at, weekday=args.weekday, save=args.save)
    elif args.command == "compare":
        result = compare_records(args.before, args.after)
    elif args.id is not None:
        if args.method is not None or args.limit is not None:
            raise ValueError("按指纹回看时不能再指定列表筛选条件")
        result = read_record(args.id)
    else:
        result = list_records(method=args.method, limit=args.limit if args.limit is not None else 20)
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    if args.command == "run" and result.get("unavailable"):
        print("选股存在无法评估的成员，请核对 unavailable。", file=sys.stderr)
        raise SystemExit(1)
    if args.command == "run" and any(
        len(c["financials"]["evidence"]) < 2 or "source" not in c["disclosures"]
        or c["disclosures"].get("truncated") for c in result.get("companies", [])
    ):
        print("联合研究缺少同期财报或完整公告索引，请核对各公司的 gaps。", file=sys.stderr)
        raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python3 -m equity_agent_lab")
    commands = parser.add_subparsers(dest="command", required=True)
    summary = commands.add_parser("summarize", help="从标准输入读取 JSON 收盘序列，计算涨跌和回撤")
    summary.add_argument("--save", action="store_true", help="额外保存结果摘要到当前目录的 results/")
    _add_queries(commands)
    _add_backtest(commands)
    _add_research(commands)
    _add_analysis(commands)
    _add_periodic(commands)
    args = parser.parse_args()

    try:
        if args.command in ("run", "schedule", "history", "compare"):
            _periodic(args)
            return
        if args.command == "query":
            _query(args)
            return
        if args.command == "backtest":
            _backtest(args)
            return
        if args.command in ("screen", "validate"):
            _research(args)
            return
        if args.command == "analyze":
            _analyze(args)
            return
        result = summarize(read_series(sys.stdin))
        if args.save:
            print(f"结果文件 {save(result, Path('results'))}", file=sys.stderr)
        sys.stdout.write(render(result))
    except (OSError, ValueError, DecimalException) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
