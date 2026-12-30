"""Serialize only final metrics and the identifiers needed to verify them."""

import json
import os
import re
import stat
from contextlib import ExitStack, contextmanager
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from .engines import PriceSummary

RESULTS = Path("data/results")


def check_result_directory(directory: Path) -> None:
    if directory.is_symlink() or (directory.parts[-2:] == RESULTS.parts and directory.parent.is_symlink()):
        raise ValueError("结果目录不能是软链接")


def render(summary: PriceSummary) -> str:
    return json.dumps(asdict(summary), indent=2, allow_nan=False) + "\n"


def save(summary: PriceSummary, directory: Path) -> Path:
    return _write(directory, summary.method, summary.input_sha256, render(summary))


def backtest_record(result: dict) -> dict:
    # Never persist the input series or the day-by-day mark-to-market curve.
    fields = ("method", "symbol", "currency", "source", "start", "end", "strategy",
              "input_sha256", "run_sha256", "suspended_dates", "warnings", "metrics",
              "pending", "orders")
    return {k: result[k] for k in fields}


def save_backtest(result: dict, directory: Path) -> Path:
    text = json.dumps(backtest_record(result), indent=2, ensure_ascii=False, allow_nan=False)
    return _write(directory, result["method"], result["run_sha256"], text + "\n")


def research_record(result: dict) -> dict:
    # The live ranking may contain raw financial fields. Persist rank and symbol only.
    selection = result.get("selection", result)
    ranking = [{"rank": row["rank"], "symbol": row["symbol"]} for row in selection["ranking"]]
    summary = {**selection, "ranking": ranking}
    return {**result, "selection": summary} if "selection" in result else summary


def save_research(result: dict, directory: Path) -> Path:
    text = json.dumps(research_record(result), indent=2, sort_keys=True, ensure_ascii=False,
                      allow_nan=False)
    return _write(directory, result["method"], result["run_sha256"], text + "\n")


def save_analysis(result: dict, directory: Path) -> Path:
    # analyze assembles the report from derived metrics and source locators only.
    text = json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return _write(directory, result["method"], result["run_sha256"], text + "\n")


@contextmanager
def staging_file(destination: Path, prefix: str, payload: bytes):
    """Stage one atomic publication in a private workspace and clean it on all exits."""
    root = Path.cwd() / "tmp"
    if root.is_symlink():
        raise ValueError("项目临时目录不能是软链接")
    root.mkdir(mode=0o700, exist_ok=True)
    # Hard links cannot cross filesystems, e.g. a checkout on an external drive
    # publishing a per-user LaunchAgent on the system volume.
    if root.stat().st_dev != destination.stat().st_dev:
        root = destination
    with TemporaryDirectory(dir=root, prefix=prefix) as task:
        staged = Path(task) / "pending.tmp"
        with open(staged, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        yield staged


def _write(directory: Path, method: str, digest: str, text: str) -> Path:
    if not re.fullmatch(r"[a-z0-9-]+", method) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("结果类型或指纹无效")
    check_result_directory(directory)
    # mkdir(parents=True) only applies mode to the leaf. Protect a fresh data/
    # before the CLI creates it ahead of the database or model configuration.
    if directory.parts[-2:] == RESULTS.parts:
        directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / f"{method}-{digest}.json"
    return publish_file(path, text.replace("\n", os.linesep).encode("utf-8"), "result-")


def publish_file(path: Path, payload: bytes, prefix: str) -> Path:
    """Atomically publish to a prepared directory, reusing only an exact match."""
    directory = path.parent
    with ExitStack() as cleanup:
        # Anchor result lookup and publication to the opened directory where supported.
        root, directory_fd = directory, None
        if os.name == "posix":
            directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            cleanup.callback(os.close, directory_fd)
            root = Path(".")
        target = root / path.name

        def opener(name, flags):
            flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            return os.open(name, flags, 0o600, dir_fd=directory_fd)

        def reusable():
            try:
                info = os.stat(target, dir_fd=directory_fd, follow_symlinks=False)
            except FileNotFoundError:
                return False
            if stat.S_ISREG(info.st_mode) and info.st_size == len(payload):
                with open(target, "rb", opener=opener) as current:
                    if (os.path.samestat(info, os.fstat(current.fileno()))
                            and current.read(len(payload) + 1) == payload):
                        return True
            raise FileExistsError(f"已有结果不一致，已保留原文件 {path}") from None

        if reusable():
            return path
        # link publishes a complete inode only if no other writer has claimed the name.
        staged = cleanup.enter_context(staging_file(directory, prefix, payload))
        try:
            os.link(staged, target, dst_dir_fd=directory_fd)
        except FileExistsError:
            if not reusable():
                raise
    return path
