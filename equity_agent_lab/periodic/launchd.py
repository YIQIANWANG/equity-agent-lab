"""Explicit, per-user macOS scheduling for the same command used by manual runs."""

import hashlib
import os
import plistlib
import re
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.parsers.expat import ExpatError


def _plist(label, cwd, job, at, weekday, save):
    if not isinstance(at, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", at):
        raise ValueError("请指定本机时间 HH:MM（00:00 至 23:59）")
    hour, minute = map(int, at.split(":"))
    interval = {"Hour": hour, "Minute": minute}
    if weekday is not None:
        if type(weekday) is not int or not 1 <= weekday <= 7:
            raise ValueError("星期须为 1 至 7 的整数（周一至周日）")
        interval["Weekday"] = weekday
    # Keep the venv entry point even if it is a symlink to a base interpreter.
    args = [os.path.abspath(sys.executable), "-B", "-m", "equity_agent_lab", "run", "--job", str(job)]
    if save:
        args.append("--save")
    return {
        "Label": label, "WorkingDirectory": str(cwd), "ProgramArguments": args,
        "StartCalendarInterval": interval, "StandardOutPath": "/dev/null", "StandardErrorPath": "/dev/null",
    }


def _existing(path, label, cwd, job):
    """Only recognize a byte-for-byte match to a plist this adapter can emit."""
    for directory in (path.parent.parent, path.parent):
        if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
            raise ValueError("LaunchAgents 目录异常或为软链接")
    if path.is_symlink():
        raise ValueError("拒绝操作软链接形式的调度配置")
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("调度配置路径被占用")
    raw = path.read_bytes()
    try:
        obj = plistlib.loads(raw)
        calendar = obj["StartCalendarInterval"]
        at = f"{calendar['Hour']:02d}:{calendar['Minute']:02d}"
        expected = _plist(label, cwd, job, at, calendar.get("Weekday"), "--save" in obj["ProgramArguments"])
        if plistlib.dumps(expected) != raw:
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, ExpatError, plistlib.InvalidFileException):
        raise ValueError("已有调度配置与项目或解释器不符，保留原文件") from None
    return raw


def _launchctl(command, *args):
    try:
        proc = subprocess.run(
            ["/bin/launchctl", command, *args], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if command == "print" else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=15, encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError(f"无法完成 launchctl {command}，请检查图形登录会话和调度状态") from None
    # print returns 113 when this domain has no such service.
    if proc.returncode and not (command == "print" and proc.returncode == 113):
        raise ValueError(f"launchctl {command} 失败，退出码 {proc.returncode}")
    return proc


def _status(raw, output):
    result = {"at": None, "weekday": None, "save": None, "last_exit_code": None}
    if raw is not None:
        config = plistlib.loads(raw)
        interval = config["StartCalendarInterval"]
        result.update(at=f"{interval['Hour']:02d}:{interval['Minute']:02d}",
                      weekday=interval.get("Weekday"), save="--save" in config["ProgramArguments"])
    # print is human-readable, not a stable API. Only expose an unambiguous integer.
    matches = re.findall(r"^[ \t]*last exit code[ \t]*=[ \t]*(-?[0-9]{1,10})[ \t]*$", output, re.M)
    if len(matches) == 1:
        result["last_exit_code"] = int(matches[0])
    return result


def _remove(path, original):
    if path.is_symlink() or not path.is_file() or path.read_bytes() != original:
        raise ValueError("调度配置发生变化，拒绝删除")
    path.unlink()


def schedule(action: str, job: Path, *, at=None, weekday=None, save=False) -> dict:
    """Preview anywhere. Only explicit enable / disable can change a user's LaunchAgent."""
    if action not in ("preview", "enable", "status", "disable") or type(save) is not bool:
        raise ValueError("调度操作或保存选项无效")
    cwd = Path.cwd()
    # The job may have been deleted by the time status or disable is requested.
    job = job.expanduser()
    job = job.parent.resolve() / job.name
    digest = hashlib.sha256(os.fsencode(cwd) + b"\0" + os.fsencode(job)).hexdigest()[:24]
    label = "local.equity-agent-lab." + digest
    path = Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"
    result = {"action": action, "label": label, "path": str(path)}
    if action in ("preview", "enable"):
        if job.is_symlink() or not job.is_file():
            raise ValueError("调度任务必须是存在的普通文件，不能是软链接")
        result["plist"] = _plist(label, cwd, job, at, weekday, save)
        if action == "preview":
            return result
    elif at is not None or weekday is not None or save:
        raise ValueError("仅 preview 和 enable 接受调度时间、星期和保存选项")

    if sys.platform != "darwin":
        raise ValueError("当前系统仅支持 preview，实际调度需 macOS 图形登录会话")
    domain = f"gui/{os.getuid()}"
    original = _existing(path, label, cwd, job)
    target = f"{domain}/{label}"
    service = _launchctl("print", target)
    loaded = service.returncode == 0
    changed = False
    if action == "status":
        result.update(_status(original, service.stdout if loaded and service.stdout else ""))
    if action != "status" and loaded and original is None:
        raise ValueError("已加载同名服务但缺少本项目的配置，拒绝修改")
    if action == "enable":
        wanted = plistlib.dumps(result["plist"])
        if original is not None and original != wanted:
            raise ValueError("调度设置不同，请先 disable 再 enable")
        if original is None:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Publish a complete private file atomically without replacing any existing entry.
            with NamedTemporaryFile(dir=path.parent, prefix=".equity-") as temp:
                temp.write(wanted)
                temp.flush()
                os.link(temp.name, path)
        if not loaded:
            try:
                _launchctl("bootstrap", domain, str(path))
            except ValueError:
                # A timed-out bootstrap may already have reached the service manager.
                # Preserve its matching plist unless absence is confirmed.
                if original is None and _launchctl("print", target).returncode == 113:
                    _remove(path, wanted)
                raise
            loaded = changed = True
    elif action == "disable" and original is not None:
        if loaded:
            _launchctl("bootout", domain, str(path))
        _remove(path, original)
        loaded, changed = False, True
    return {**result, "installed": path.exists(), "loaded": loaded, "changed": changed}
