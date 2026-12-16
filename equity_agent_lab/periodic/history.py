"""Read existing manual and scheduled research records directly, without an extra database."""

import json
import os
import re
import stat
from dataclasses import fields
from datetime import datetime
from pathlib import Path

from ..analysis.handoff import read_selection
from ..backtest.data import fingerprint
from ..engines import PriceSummary
from ..market.common import SHANGHAI
from ..providers import unique_fields
from ..storage import backtest_record, research_record
from .comparison import compare_results


METHODS = ("close-summary-v1", "daily-long-v1", "screen-v1", "holdout-v1", "joint-review-v1", "failure-v1")
_FILENAME = re.compile(r"(" + "|".join(METHODS) + r")-([a-f0-9]{64})\.json")


def record_id(result):
    return result["input_sha256"] if result["method"] == "close-summary-v1" else result["run_sha256"]


def _matches(directory, prefix="", method=None):
    directory = Path(directory)
    if directory.is_symlink():
        raise ValueError("拒绝读取软链接结果目录")
    if not directory.exists():
        return
    for path in directory.iterdir():
        match = _FILENAME.fullmatch(path.name)
        if match and match[2].startswith(prefix) and (method is None or match[1] == method):
            yield path, match[1], match[2]


def _check_screen(selection):
    digest = fingerprint([selection[k] for k in
                          ("method", "plan", "evidence", "unavailable", "excluded", "selected")])
    if selection["method"] != "screen-v1" or selection["run_sha256"] != digest:
        raise ValueError("选股指纹不一致")
    # Missing data and empty selections are valid historical results, not usable M4 inputs.
    if not selection["unavailable"] and selection["selected"]:
        read_selection(selection)


def _verify(result, method, digest):
    if result["method"] != method or record_id(result) != digest:
        raise ValueError("文件名与记录不符")
    if method == "close-summary-v1":
        # Prices are intentionally absent, so the original series cannot be re-hashed.
        valid = set(result) == {f.name for f in fields(PriceSummary)}
    elif method == "daily-long-v1":
        expected = fingerprint([method, result["strategy"], result["input_sha256"]])
        valid = expected == digest and result == backtest_record(result)
    elif method in ("screen-v1", "holdout-v1"):
        selection = result if method == "screen-v1" else result["selection"]
        _check_screen(selection)
        valid = result == research_record(result)
        if method == "holdout-v1":
            train = dict(result["training"])
            frozen = train.pop("frozen_sha256")
            expected = fingerprint([result["engine"], selection["run_sha256"], result["benchmark"], train])
            valid = (valid and frozen == expected
                     and fingerprint([method, frozen, result["out_of_sample"]]) == digest)
    else:
        valid = fingerprint({k: v for k, v in result.items() if k != "run_sha256"}) == digest
    if not valid:
        raise ValueError("记录格式或指纹不一致")


def _open_record(path, method, digest):
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError

        def opener(name, flags):
            return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))

        with open(path, encoding="utf-8", opener=opener) as stream:
            saved_at = datetime.fromtimestamp(os.fstat(stream.fileno()).st_mtime, SHANGHAI)
            result = json.load(stream, object_pairs_hook=unique_fields)
        _verify(result, method, digest)
        return saved_at, result
    except (OSError, KeyError, TypeError, AttributeError, ValueError, ArithmeticError, RecursionError):
        raise ValueError(f"文件不可用、格式错误或指纹不匹配，已拒绝读取 {path.name}") from None


def read_record(identifier, directory=Path("results")):
    """Resolve an unambiguous SHA-256 prefix, never an arbitrary file path."""
    if not isinstance(identifier, str) or not re.fullmatch("[a-f0-9]{8,64}", identifier):
        raise ValueError("请使用 8 至 64 位小写十六进制结果指纹")
    matches = list(_matches(directory, identifier))
    if not matches:
        raise ValueError("未找到该研究记录")
    if len(matches) != 1:
        raise ValueError("指纹前缀不唯一，请提供更多位数")
    return _open_record(*matches[0])[1]


def _describe(result):
    method = result["method"]
    if method == "failure-v1":
        return {k: result[k] for k in ("day", "job", "stage", "reason")}
    if method in ("close-summary-v1", "daily-long-v1"):
        metrics = result.get("metrics", result)
        row = {key: result[key] for key in ("symbol", "start", "end")}
        if method == "daily-long-v1":
            row["strategy"] = {k: result["strategy"][k] for k in ("name", "version")}
        return {**row, "return_pct": metrics["return_pct"]}
    if method == "screen-v1":
        return {"as_of": result["as_of"], "selected": result["selected"],
                "unavailable": len(result["unavailable"])}
    if method == "holdout-v1":
        test = result["out_of_sample"]
        return {"as_of": result["selection"]["as_of"], "end": test["end"],
                "winner": result["training"]["winner"], "return_pct": test["results"][0]["portfolio"]["return_pct"]}
    return {"as_of": result["as_of"], "period": result["period"],
            "companies": {c["symbol"]: c["status"] for c in result["companies"]}}


def is_synthetic(record):
    phases = [record.get(k, {}) for k in ("training", "out_of_sample")]
    evidence = record.get("selection", record).get("evidence", {})
    sources = [phase.get("inputs", {}) for phase in phases] + [evidence]
    return (record.get("synthetic") is True or record.get("source") == "synthetic"
            or any(p.get("benchmark_source") == "synthetic" for p in phases)
            or any(isinstance(v, dict) and v.get("source") == "synthetic"
                   for group in sources if isinstance(group, dict) for v in group.values()))


def list_records(directory=Path("results"), *, method=None, limit=20, mark_samples=False):
    if type(limit) is not int or limit < 1 or (method is not None and method not in METHODS):
        raise ValueError("历史查询的类型或条数无效")
    rows, invalid = [], []
    for path, kind, digest in _matches(directory, method=method):
        try:
            saved, result = _open_record(path, kind, digest)
            rows.append({"id": digest, "method": kind, "saved_at": saved.isoformat(), **_describe(result)})
            if mark_samples:
                rows[-1]["synthetic"] = is_synthetic(result)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            invalid.append(path.name)
    rows.sort(key=lambda row: (row["saved_at"], row["id"]), reverse=True)
    return {"records": rows[:limit], "total": len(rows), "invalid": sorted(invalid)}


def compare_records(before, after, directory=Path("results")):
    left = read_record(before, directory)
    right = read_record(after, directory)
    if any(r["method"] == "failure-v1" for r in (left, right)):
        raise ValueError("失败摘要不参与研究结果比较")
    return {"before_id": record_id(left), "after_id": record_id(right), **compare_results(left, right)}
