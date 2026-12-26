"""Project-local state for the workbench. No Desktop profile is imported."""
import argparse
import fcntl
import hashlib
import os
import shutil
import stat
from pathlib import Path
from tempfile import TemporaryDirectory


def legacy_home():
    return Path.home() / ".equity-lab-dsh"


def project_home(root):
    return Path(root).resolve() / "data/dsh-home"


def _check(path):
    info = path.lstat()
    if (info.st_uid != os.getuid() or not (stat.S_ISDIR(info.st_mode)
            or (stat.S_ISREG(info.st_mode) and info.st_nlink == 1))):
        raise ValueError("运行目录中含链接、特殊文件或其他用户的内容")


def prepare(root):
    dest = project_home(root)
    for folder in (dest.parent, dest):
        if folder == dest and not folder.exists() and legacy_home().exists():
            raise ValueError("请先停服并迁移旧 DSH 会话目录，见 README")
        folder.mkdir(mode=0o700, exist_ok=True)
        _check(folder)
    return dest


def _manifest(folder):
    _check(folder)
    if not folder.is_dir():
        raise ValueError("运行目录无效")
    result = {}
    def fail(error):
        raise error
    for parent, dirs, files in os.walk(folder, onerror=fail):
        for name in dirs + files:
            path = Path(parent) / name
            _check(path)
            digest = hashlib.sha256()
            if name in files:
                with path.open("rb") as src:
                    for block in iter(lambda: src.read(65536), b""):
                        digest.update(block)
            result[path.relative_to(folder)] = digest.digest() if name in files else None
    return result


def migrate(root, action):
    dest = project_home(root)
    data = dest.parent
    data.mkdir(mode=0o700, exist_ok=True)
    _check(data)
    src = legacy_home()
    backup = data / "dsh-home.before-migration"
    fd = os.open(data / "server.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        _check(data / "server.lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = _manifest(src)
        if action == "copy":
            if os.path.lexists(dest) or os.path.lexists(backup):
                raise ValueError("目标或备份已存在，拒绝合并")
            with TemporaryDirectory(dir=data, prefix=".migrate-") as tmp:
                stage = Path(tmp) / "home"
                shutil.copytree(src, stage, symlinks=True)
                stage.chmod(0o700)
                if before != _manifest(stage) or before != _manifest(src):
                    raise ValueError("数据变化，迁移中止")
                stage.rename(dest)
            return
        if before != _manifest(dest):
            raise ValueError("两端内容不同，保留双方供核对")
        if action == "rollback":
            if os.path.lexists(backup):
                raise ValueError("备份已存在")
            dest.rename(backup)
        elif action == "retire":
            if os.path.lexists(backup):
                raise ValueError("备份已存在")
            src.rename(backup)
        elif action != "verify":
            raise ValueError("未知操作")
    finally:
        os.close(fd)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="停服后迁移专属的工作台 DSH 目录")
    parser.add_argument("action", choices=["copy", "verify", "rollback", "retire"])
    parser.add_argument("--exclusive", action="store_true", required=True,
                        help="已确认旧目录没有被其他实例或独立模型使用")
    try:
        migrate(Path(__file__).resolve().parents[2], parser.parse_args().action)
    except BlockingIOError:
        raise SystemExit("先停止正在运行的工作台") from None
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc) if isinstance(exc, ValueError) else "请检查目录、锁和文件权限") from None
    print("完成，未合并或删除历史。")
