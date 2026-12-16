"""Opt-in native DSH MCP extension. Render a separate overlay, never edit a home profile."""
import json
import os
import re
import secrets
import stat
import sys
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOKEN_PREFIX = "equity-agent-lab:desktop:v1:"


def read_token(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.getuid() or info.st_size != len(TOKEN_PREFIX) + 64):
        raise ValueError("拒绝非项目控制令牌")
    content = path.read_text(encoding="ascii")
    if not re.fullmatch(TOKEN_PREFIX + "[a-f0-9]{64}", content):
        raise ValueError("令牌格式错误")
    return content[len(TOKEN_PREFIX):]


def overlay(root=ROOT):
    return [{"insert": [{
        "id": "mcp-server-equity-desktop", "name": "@deepseek-ai/dsh-mcp-manager/server",
        "config": {"serverName": "equity-desktop", "transport": "stdio", "cwd": str(root),
                   "command": str(root / ".venv/bin/python"),
                   "args": ["-B", "-m", "equity_agent_lab.workbench.mcp", "--desktop"]},
    }]}]


def configure(path, enable):
    """Only create or remove a file exclusively owned by this extension."""
    content = (json.dumps(overlay(), indent=2, ensure_ascii=False) + "\n").encode()
    if path.is_symlink():
        raise ValueError("拒绝操作软链接")
    if path.exists():
        if not path.is_file() or path.read_bytes() != content:
            raise ValueError("非本项目独立补丁或已修改，保留原文件")
        if not enable:
            path.unlink()
    elif enable:
        with path.open("xb") as stream:
            stream.write(content)


@contextmanager
def channel(store, enabled):
    path = store.path.parent / "desktop.token"
    # A restart revokes all desktop grants, including after removal of the plugin.
    for row in store.all("sessions"):
        if row.get("owner") == "desktop":
            store.put("sessions", row["id"], dict(row, owner="web", epoch=row["epoch"]+1), row["rev"])
    if not enabled:
        yield None
        return
    if path.exists() or path.is_symlink():
        read_token(path)
        path.unlink()
    key = secrets.token_hex(32)
    with open(path, "x", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
        stream.write(TOKEN_PREFIX + key)
    try:
        yield key
    finally:
        try:
            if read_token(path) == key:
                path.unlink()
        except (ValueError, FileNotFoundError):
            pass


if __name__ == "__main__":
    if len(sys.argv) == 1:
        print(json.dumps(overlay(), indent=2, ensure_ascii=False))
    elif len(sys.argv) == 3 and sys.argv[1] in ("install", "rollback"):
        configure(Path(sys.argv[2]), sys.argv[1] == "install")
    else:
        raise SystemExit("用法：python -m equity_agent_lab.workbench.desktop [install|rollback 独立补丁文件]")
