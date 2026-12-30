"""Opt-in, per-checkout workbench service. Only the CLI may mutate launchd."""
import argparse
import fcntl
import hashlib
import json
import os
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

from ..periodic.launchd import _launchctl, _remove
from ..storage import staging_file

ROOT = Path(__file__).resolve().parents[2]
_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
_FLAGS = {"EAL_DSH_ENABLED"}
_ROUTE = {"EAL_DSH_PROVIDER", "EAL_DSH_MODEL", "EAL_DSH_HOME"}
_ACTIONS = ("start", "stop", "restart", "status", "enable", "disable", "configure")
_DETAIL = {
    "running": "后台服务正在监听本机端口",
    "starting": "后台服务正在启动",
    "stopped": "后台服务未运行",
    "external": "端口已由前台服务或其他进程占用",
    "conflict": "服务归属或配置不匹配，未接管",
    "unavailable": "无法确认后台状态，请检查 macOS 图形登录会话",
}


class Conflict(ValueError):
    """A file, listener or loaded job is not ours. Fail closed."""


def _read(path):
    if path.is_symlink():
        raise Conflict("拒绝操作符号链接")
    if not path.exists():
        return None
    info = path.stat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o022 or info.st_size > 65536):
        raise Conflict("服务配置路径被占用")
    return path.read_bytes()


def _create(path, raw):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with staging_file(path.parent, "workbench-", raw) as staged:
        os.link(staged, path)  # Atomic, never replace an existing file.


def _validate(env, *, check_paths=True):
    if not isinstance(env, dict) or env.keys() - (_FLAGS | _ROUTE | {"EAL_DSH_BIN", "node"}):
        raise ValueError("后台模型配置存在未知字段")
    if any(not isinstance(value, str) or not value.strip() or not value.isprintable()
           for value in env.values()) or any(env[key] not in ("0", "1") for key in _FLAGS & env.keys()):
        raise ValueError("后台模型配置无效")
    if env.get("EAL_DSH_ENABLED") == "1":
        if not _ROUTE <= env.keys():
            raise ValueError("请提供完整的独立模型路由")
        try:
            from .models import FileModel
            FileModel(provider=env["EAL_DSH_PROVIDER"], model=env["EAL_DSH_MODEL"])
        except (ValueError, ImportError):
            raise ValueError("请检查模型编号、提供方和工作台依赖") from None
        home = Path(env["EAL_DSH_HOME"])
        if (not home.is_absolute() or home.is_symlink() or (check_paths and not home.is_dir())
                or home.resolve() in (ROOT, ROOT / ".dsh", Path.home(), Path.home() / ".dsh")):
            raise ValueError("独立模型目录不可用")
    elif _ROUTE & env.keys():
        raise ValueError("请明确启用独立模型或清除独立路由配置")
    for key in ("EAL_DSH_BIN", "node"):
        if key in env:
            binary = Path(env[key])
            if (not binary.is_absolute()
                    or (check_paths and (not binary.is_file() or not os.access(binary, os.X_OK)))):
                raise ValueError("后台命令路径不可用")
    return env


def _capture():
    env = {k: os.environ[k] for k in _FLAGS if k in os.environ}
    if env.get("EAL_DSH_ENABLED") != "0":
        env.update({k: os.environ[k] for k in _ROUTE if k in os.environ})
    binary = shutil.which(os.environ.get("EAL_DSH_BIN", "dsh"))
    if not binary and ("EAL_DSH_BIN" in os.environ or env.get("EAL_DSH_ENABLED") == "1"):
        raise ValueError("未找到 DSH 可执行文件")
    if binary:
        env["EAL_DSH_BIN"] = binary
    node = shutil.which("node")
    if node:
        env["node"] = node
    return _validate(env)


def _encode(env):
    profile = {"format": "workbench-v1", "mode": env.get("EAL_DSH_ENABLED", "desktop"), "route": env}
    return json.dumps(profile, sort_keys=True).encode()


def _route(path, *, initialize=False, configure=False):
    """Only an explicit offline reconfiguration may replace an existing profile."""
    raw = _read(path)
    if raw is not None:
        profile = json.loads(raw)
        # A stopped, disabled service can replace a stale path after an upgrade.
        # The original record must still be canonical, and _capture checks all new paths.
        route = profile.get("route") if isinstance(profile, dict) else None
        # Validate old profiles without forwarding their retired flag to the workbench.
        env = route
        if isinstance(route, dict) and route.get("EAL_DESKTOP_ENABLED") in ("0", "1"):
            env = route.copy()
            del env["EAL_DESKTOP_ENABLED"]
        _validate(env, check_paths=not configure)
        if _encode(route) != raw:
            raise Conflict("无法确认后台路由文件来源，保留原文件")
        if not configure:
            return env
    elif not initialize and not configure:
        raise ValueError("后台路由丢失，请恢复原文件或先 disable、stop 后按目标环境运行 configure")
    env = _capture()
    wanted = _encode(env)
    if raw is None:
        _create(path, wanted)
    elif wanted != raw:
        with staging_file(path.parent, "route-", wanted) as staged:
            if _read(path) != raw:
                raise Conflict("后台路由配置已变化，保留原文件")
            os.replace(staged, path)
    return env


def _listeners():
    # No HTTP probe: an unrelated process must receive neither credentials nor requests.
    result = subprocess.run(["/usr/sbin/lsof", "-nP", "-t", "-iTCP:8765", "-sTCP:LISTEN"],
                            stdin=subprocess.DEVNULL, capture_output=True, check=False, timeout=3, text=True)
    pids = result.stdout.splitlines()
    if result.stderr or result.returncode != (0 if pids else 1) or not all(p.isdecimal() for p in pids):
        raise ValueError("无法验证端口归属")
    return set(pids)


def _server_idle():
    """A prior server may still be draining tasks after it stopped listening."""
    path = ROOT / "data/server.lock"
    if path.is_symlink():
        raise Conflict("服务锁不能是符号链接")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return True
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise Conflict("服务锁文件归属异常")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False
    finally:
        os.close(fd)


class _Service:
    def __init__(self):
        if sys.platform != "darwin":
            raise ValueError("需要 macOS 图形登录会话")
        self.domain = f"gui/{os.getuid()}"
        label = "local.equity-agent-lab.workbench." + hashlib.sha256(os.fsencode(ROOT)).hexdigest()[:20]
        self.target = f"{self.domain}/{label}"
        self.local = ROOT / "data" / (label + ".plist")
        self.login = Path.home() / "Library/LaunchAgents" / (label + ".plist")
        self.route = ROOT / "data/workbench-launch.json"
        for directory in (self.local.parent, self.login.parent.parent, self.login.parent):
            if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
                raise Conflict("后台配置目录被占用")
        self.python = str(ROOT / ".venv/bin/python")
        self.args = [self.python, "-B", "-E", "-s", "-m", "equity_agent_lab.workbench.service", "_serve"]
        # A failed launch must not spin if a different process owns 8765.
        self.payload = plistlib.dumps({"Label": label, "Program": self.python, "ProgramArguments": self.args,
                                          "WorkingDirectory": str(ROOT), "RunAtLoad": True,
                                          "StandardOutPath": "/dev/null", "StandardErrorPath": "/dev/null"})

    def inspect(self):
        local, login = _read(self.local), _read(self.login)
        if any(raw is not None and raw != self.payload for raw in (local, login)):
            raise Conflict("已有配置不属于当前工作台")
        job = _launchctl("print", self.target)
        loaded = job.returncode == 0
        owners = _listeners()
        state = "external" if owners else "stopped"
        if loaded:
            # The print format may change across macOS versions. Require an exact
            # path and command match before addressing a currently registered job.
            paths = re.findall(r"^\s*path = (.+)$", job.stdout, re.MULTILINE)
            programs = re.findall(r"^\s*program = (.+)$", job.stdout, re.MULTILINE)
            args = re.findall(r"^\s*arguments = \{\n([^{}]*)^\s*\}", job.stdout, re.MULTILINE)
            pids = re.findall(r"^\s*pid = (\d+)$", job.stdout, re.MULTILINE)
            if (not local or len(paths) != 1 or paths[0] not in (str(self.local), str(self.login))
                    or programs != [self.python] or len(args) != 1
                    or [s.strip() for s in args[0].strip().splitlines()] != self.args
                    or len(pids) > 1 or (owners and owners != set(pids))):
                raise Conflict("无法确认已加载服务的归属")
            state = "running" if owners else "starting" if pids else "stopped"
        return {"state": state, "managed": loaded, "autostart": login is not None, "detail": _DETAIL[state]}

    def prepare(self, state, *, configure=False):
        if (not Path(self.python).is_file() or not os.access(self.python, os.X_OK)
                or os.getenv("EAL_DSH_PATCH")):
            raise ValueError("请检查项目虚拟环境与 DSH 配置")
        local = _read(self.local)
        if local is not None and local != self.payload:
            raise Conflict("后台配置已变化")
        if configure and local is None and _read(self.route) is not None:
            raise Conflict("缺少项目注册记录，拒绝覆盖已有路由")
        first = local is None and not state["managed"] and not state["autostart"]
        route = _route(self.route, initialize=first, configure=configure)
        for key in (_FLAGS | _ROUTE | {"EAL_DSH_BIN"}) & os.environ.keys():
            if key in _ROUTE and os.getenv("EAL_DSH_ENABLED") == "0":
                continue
            value = shutil.which(os.environ[key]) if key == "EAL_DSH_BIN" else os.environ[key]
            if not value or value != route.get(key):
                raise ValueError("环境与已保存的后台路由不同，拒绝静默切换")
        raw = _read(self.local)
        if raw is None:
            _create(self.local, self.payload)
        elif raw != self.payload:
            raise Conflict("后台配置已变化")

    def serve(self):
        # Read exactly the persisted route, even when launchd has unrelated settings.
        if Path.cwd() != ROOT or (ROOT / "tmp").is_symlink():
            raise Conflict("工作目录或临时目录无效")
        route = _route(self.route)
        node = route.pop("node", None)
        path = f"{Path(node).parent}:{_PATH}" if node else _PATH
        env = dict(PATH=path, HOME=str(Path.home()), LANG="en_US.UTF-8", TMPDIR=str(ROOT / "tmp"), **route)
        if _listeners() or not _server_idle():
            raise Conflict("本机端口或服务锁已占用")
        os.execve(self.python, [self.python, "-B", "-m", "equity_agent_lab.workbench"], env)

    def wait(self, running):
        deadline = time.monotonic() + 20
        for _ in range(100):
            state = self.inspect()
            if running and state["state"] == "running":
                return state
            if not running and not state["managed"] and state["state"] == "stopped" and _server_idle():
                return state
            if time.monotonic() >= deadline:
                break
            time.sleep(.2)
        raise ValueError("服务状态未确认，请稍后检查 status")

    def change(self, action):
        state = self.inspect()
        if action == "disable":
            if state["autostart"]:
                _remove(self.login, self.payload)
            return self.inspect()
        if action == "enable":
            self.prepare(state)
            if not state["autostart"]:
                _create(self.login, self.payload)
            return self.inspect()
        if state["state"] == "external":
            raise Conflict("本机端口已由前台或其他程序占用，不接管")
        if not state["managed"] and not _server_idle():
            raise Conflict("存在仍持有服务锁的进程，请稍后重试")
        if action == "configure":
            if state["managed"] or state["autostart"]:
                raise Conflict("请先 disable 和 stop，再配置后台路由")
            self.prepare(state, configure=True)
            return dict(state, detail="已按当前环境配置后台路由，尚未启动")
        if action != "stop":
            self.prepare(state)
        if action == "start" and state["state"] in ("running", "starting"):
            return state if state["state"] == "running" else self.wait(True)
        if state["managed"]:
            _launchctl("bootout", self.target)
            state = self.wait(False)
        if action == "stop":
            return state
        _launchctl("bootstrap", self.domain, str(self.local))
        return self.wait(True)


def service_status():
    """Read-only projection. Do not report environment, paths or raw daemon output."""
    try:
        return _Service().inspect()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        state = "conflict" if isinstance(exc, Conflict) else "unavailable"
        return {"state": state, "managed": False, "autostart": None, "detail": _DETAIL[state]}


def control(action):
    if action == "status":
        return service_status()
    if action not in _ACTIONS or Path.cwd() != ROOT:
        raise ValueError("请从项目目录运行后台服务命令")
    service = _Service()
    service.local.parent.mkdir(mode=0o700, exist_ok=True)
    flags = os.O_CREAT | os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW
    fd = os.open(service.local.parent / "workbench-service.lock", flags, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Conflict("无法锁定服务配置")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return service.change(action)
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description="管理本机工作台服务")
    parser.add_argument("action", choices=_ACTIONS)
    try:
        if sys.argv[1:] == ["_serve"]:
            _Service().serve()
            return
        result = control(parser.parse_args().action)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        message = str(exc) if type(exc) in (ValueError, Conflict) else "服务管理失败，请检查本机登录会话及配置"
        raise SystemExit(message) from None
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
