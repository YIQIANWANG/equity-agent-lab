"""Run the same deterministic research entry points manually or from a scheduler."""

import json
import re
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, time, timedelta
from decimal import Decimal, DecimalException
from pathlib import Path

from .. import market, storage
from ..analysis import analyze
from ..analysis.handoff import read_selection
from ..backtest import parse_strategy, run_backtest
from ..backtest.data import fingerprint
from ..engines import summarize
from ..market.benchmark import BENCHMARKS
from ..market.common import SHANGHAI
from ..market.trading import trading_days
from ..providers import CloseSeries, read_json, read_series
from ..research import screen, validate
from ..research.plan import parse_plan
from ..strategy_inputs import online_history


COMMANDS = ("summarize", "backtest", "screen", "validate", "analyze")


class JobError(ValueError):
    def __init__(self, stage, reason):
        self.stage = stage
        self.reason = reason
        super().__init__(f"任务在 {stage} 阶段失败，{reason}")


@contextmanager
def _stage(name):
    try:
        yield
    except JobError:
        raise
    except json.JSONDecodeError as error:
        raise JobError(name, f"JSON 格式错误，第 {error.lineno} 行第 {error.colno} 列") from None
    except UnicodeError:
        raise JobError(name, "文件内容须为有效的 UTF-8") from None
    except FileExistsError:
        raise JobError(name, "已有文件与预期内容不一致，保留原文件") from None
    except OSError as error:
        # Do not serialize paths, response bodies or tracebacks in unattended runs.
        raise JobError(name, f"文件访问失败（{type(error).__name__}）") from None
    except (DecimalException, OverflowError, RecursionError):
        raise JobError(name, "输入的数值或嵌套层级超出支持范围") from None
    except ValueError as error:
        raise JobError(name, str(error)) from None


def latest_close(now=None):
    """Use the same 15:30 Shanghai availability cutoff as M1, including on holidays."""
    now = (now or datetime.now(SHANGHAI)).astimezone(SHANGHAI)
    end = now.date() if now.time() >= time(15, 30) else now.date() - timedelta(days=1)
    sessions = trading_days(end - timedelta(days=31), end)
    if not sessions:
        raise ValueError("交易所日历中找不到近期已收盘交易日")
    return max(sessions)


def _schema(job):
    if not isinstance(job, dict) or type(job.get("schema_version")) is not int or job["schema_version"] != 1:
        raise ValueError("仅支持任务 schema_version 1")
    cmd, source = job.get("command"), job.get("source")
    if cmd not in COMMANDS or source not in ("offline", "online"):
        raise ValueError("任务须指定支持的 command 和 offline 或 online 数据来源")
    mode = job.get("date_mode", "fixed")
    online = source == "online"
    if mode not in ("fixed", "latest_close") or (not online and mode != "fixed"):
        raise ValueError("日期模式须为 fixed 或在线的 latest_close")
    fixed = mode == "fixed"
    required, allowed = {"schema_version", "command", "source"}, {"date_mode"}
    if cmd in ("summarize", "backtest"):
        if online:
            required.update(("symbol", "start"))
            if fixed:
                required.add("end")
        else:
            required.add("data")
        if cmd == "backtest":
            required.add("strategy")
            allowed.add("suspended_dates")
    else:
        if cmd == "analyze":
            required.add("brief")
            if not online:
                required.add("disclosures")
        if cmd == "analyze" and "selection" in job:
            required.add("selection")
        else:
            required.add("plan")
            if not online:
                required.add("data")
            if cmd == "validate":
                required.update(("strategies", "train_end"))
                allowed.add("benchmark")
                if fixed:
                    required.add("end")
            elif not fixed:
                allowed.add("window_days")
    if required - job.keys():
        raise ValueError("任务缺少字段 " + ", ".join(sorted(required - job.keys())))
    if job.keys() - required - allowed:
        raise ValueError("任务包含未知字段或与运行方式冲突的选项")
    days = job.get("window_days", 2)
    if type(days) is not int or days < 2:
        raise ValueError("window_days 须为至少 2 的整数")
    if "symbol" in job:
        market.parse_symbol(job["symbol"])
        market._day(job["start"])
    if "end" in job:
        market._interval(job.get("start", job.get("train_end")), job["end"])
    if "train_end" in job:
        market._day(job["train_end"])
        benchmark = job.get("benchmark", "000300.SH")
        if not isinstance(benchmark, str) or benchmark not in BENCHMARKS:
            raise ValueError("不支持的基准指数")
        if fixed and job["train_end"] >= job["end"]:
            raise ValueError("样本外结束日须晚于训练截止日")
    if "suspended_dates" in job:
        dates = job["suspended_dates"]
        if not isinstance(dates, list) or len(set(map(market._day, dates))) != len(dates):
            raise ValueError("suspended_dates 需要无重复的日期列表")


def load_job(path: Path) -> dict:
    """Validate declared inputs without fetching data or enabling a schedule."""
    path = Path(path).expanduser()

    def file(name):
        if not isinstance(name, str) or not name.strip() or name == "-" or "\x00" in name:
            raise ValueError("任务输入须为文件路径，不能依赖标准输入")
        target = path.parent / name
        if not target.is_file():
            raise ValueError("找不到指定的输入文件")
        return target

    with _stage("job"):
        if not path.is_file():
            raise ValueError("找不到任务文件")
        job = read_json(path)
        _schema(job)
    for key in ("data", "disclosures", "plan", "brief", "selection", "strategy"):
        if key not in job:
            continue
        with _stage(key):
            target = file(job[key])
            if job["command"] == "summarize" and key == "data":
                with target.open(encoding="utf-8") as stream:
                    job[key] = read_series(stream)
                continue
            obj = read_json(target, float if key == "selection" else Decimal)
            if not isinstance(obj, dict) or not obj:
                raise ValueError("需要非空的 JSON 对象")
            if key == "strategy":
                obj = parse_strategy(obj)
            elif key == "selection":
                read_selection(obj)
            elif key == "plan":
                parse_plan(obj)
                if "train_end" in job and obj["as_of"] >= job["train_end"]:
                    raise ValueError("训练截止日须晚于选股日")
            elif key == "brief":
                if (type(obj.get("schema_version")) is not int or obj["schema_version"] != 1
                        or not {"event_start", "period"} <= obj.keys()):
                    raise ValueError("联合研究配置须指定版本 1、报告期和公告起点")
                if job["source"] == "online" and obj.get("synthetic"):
                    raise ValueError("合成研究配置不能用于在线任务")
            job[key] = obj
    if "strategies" in job:
        with _stage("strategies"):
            paths = job["strategies"]
            if not isinstance(paths, list) or not paths:
                raise ValueError("至少需要一份候选策略")
            job["strategies"] = [read_json(file(name)) for name in paths]
            for strategy in job["strategies"]:
                parse_strategy(strategy)
    return job


def dated_plan(plan, last, window_days=None):
    """Keep M5 jobs and workbench screens on the same inclusive calendar window."""
    dated = {**plan, "as_of": last.isoformat()}
    if window_days is not None:
        dated["history_start"] = (last - timedelta(days=window_days - 1)).isoformat()
    return dated


def _execute(job):
    command = job["command"]
    end = job.get("end")
    plan, brief = job.get("plan"), job.get("brief")
    if job.get("date_mode") == "latest_close":
        with _stage("calendar"):
            last = latest_close()
            end = last.isoformat()
            if plan and command != "validate":
                plan = dated_plan(plan, last, job.get("window_days"))
            if brief is not None:
                brief = {**brief, "as_of": end}

    data = job.get("data")
    if command in ("summarize", "backtest"):
        if job["source"] == "online":
            with _stage("history"):
                if command == "backtest":
                    data = online_history(job["strategy"], job["symbol"], job["start"], end)
                else:
                    data = market.get_history(job["symbol"], job["start"], end)
        if command == "backtest":
            with _stage(command):
                return run_backtest(job["strategy"], data, suspended_dates=job.get("suspended_dates", []))
        with _stage(command):
            if job["source"] == "online":
                if data["missing_dates"] or len(data["data"]) < 2:
                    raise ValueError("行情缺行或不足两个交易日，不能计算区间摘要")
                points = tuple((row["date"], Decimal(str(row["close"]))) for row in data["data"])
                data = CloseSeries(data["symbol"], data["source"], data["currency"], data["adjustment"], points)
            return summarize(data)

    if command == "validate":
        with _stage(command):
            return validate(plan, job["strategies"], train_end=job["train_end"], end=end,
                            benchmark=job.get("benchmark", "000300.SH"), data=data)
    selection = job.get("selection")
    if selection is None:
        with _stage("screen"):
            selection = screen(plan, data)
            if command == "analyze" and selection["unavailable"]:
                first = selection["unavailable"][0]
                raise ValueError(f"股票池存在缺证成员，{first['symbol']} {first['reason']}")
    if command == "screen":
        return selection
    with _stage("analyze"):
        return analyze(selection, brief, data=job.get("disclosures"))


def _save_failure(path, directory, error):
    path = Path(path).expanduser().absolute()
    record = {
        "method": "failure-v1", "day": datetime.now(SHANGHAI).date().isoformat(),
        "job": path.name if re.fullmatch(r"[\w.-]{1,80}", path.name) else "job",
        "job_sha256": fingerprint(str(path)),
        "stage": error.stage, "reason": error.reason,
    }
    digest = fingerprint(record)
    record["run_sha256"] = digest
    text = json.dumps(record, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False)
    return storage._write(directory, "failure-v1", digest, text + "\n")


def run_job(path: Path, *, directory=None) -> dict:
    """No writes by default. A saved job and the corresponding manual command share one file."""
    try:
        job = load_job(path)
        result = _execute(job)
        project, save = {
            "summarize": (asdict, storage.save),
            "backtest": (storage.backtest_record, storage.save_backtest),
            "screen": (storage.research_record, storage.save_research),
            "validate": (storage.research_record, storage.save_research),
            "analyze": (dict, storage.save_analysis),
        }[job["command"]]
        if directory is not None:
            with _stage("save"):
                save(result, Path(directory))
        return project(result)
    except JobError as error:
        if directory is not None and error.stage != "save":
            try:
                file = _save_failure(path, Path(directory), error)
            except (ValueError, OSError):
                raise JobError(error.stage, error.reason + "，且无法保存失败摘要") from None
            raise JobError(error.stage, f"{error.reason}，失败摘要 {file}") from None
        raise
