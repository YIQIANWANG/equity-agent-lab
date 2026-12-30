"""Install the local DSH Desktop bundle without loading a workbench or user plugins."""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "equity-lab-presets"
# Canonical JSON of the six original static inserts, including their Chinese config.name.
LEGACY_HASH = "af84534f98b6a28b30ae767ae848cf6d321245981cf0d069c37cb28806a1f8b0"
DATA_DIRS = ("reports", "strategies", "strategy-references", "results")
MANIFEST, LOCK, PATCH = "package.json", "pnpm-lock.yaml", "cordis.patch.yml"
EMPTY_LOCK = """lockfileVersion: '9.0'

settings:
  autoInstallPeers: false
  excludeLinksFromLockfile: false

importers:

  .: {}
"""


def _json(text):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("重复字段")
        return dict(pairs)

    try:
        return json.loads(text, object_pairs_hook=unique)
    except ValueError:
        raise ValueError("JSON 格式异常或字段重复，拒绝覆盖") from None


def _migrate(text):
    """Remove one known sequence only. Never evaluate !!js or reserialize user YAML."""
    lines = text.splitlines(keepends=True)
    hits = [i for i, line in enumerate(lines) if not line.lstrip().startswith("#")
            and re.search(r"\b(?:eal-|equity-lab-presets\b)", line)]
    if not hits:
        return text
    conflict = "检测到自定义、重复或不完整的 EAL 声明，请先检查 cordis.patch.yml"
    start, stop = hits[0] - 1, hits[-1] + 1
    if (start < 0 or lines[start].rstrip() != "- insert:" or hits != list(range(start + 1, start + 7))
            or any(not lines[i].startswith("    - {") for i in hits)):
        raise ValueError(conflict)
    following = next((s for s in lines[stop:] if s.strip() and not s.lstrip().startswith("#")), "")
    if following and not following.startswith("- "):
        raise ValueError(conflict)
    rows = [_json(lines[i][6:]) for i in hits]
    canonical = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if hashlib.sha256(canonical.encode()).hexdigest() != LEGACY_HASH:
        raise ValueError(conflict)
    remaining = lines[:start] + lines[stop:]
    if not any(s.strip() and not s.lstrip().startswith("#") for s in remaining):
        remaining.insert(start, "[]\r\n" if lines[start].endswith("\r\n") else "[]\n")
    return "".join(remaining)


def _append(text, field, value, depth):
    # Insert inside the original JSON without reformatting unrelated fields.
    if field:
        matches = list(re.finditer(r'"' + field + r'"\s*:\s*(?=[\[{])', text))
        if len(matches) != 1:
            raise ValueError("package.json 字段不唯一，拒绝覆盖")
        start = matches[0].end()
    else:
        start = text.index("{")
    obj, end = json.JSONDecoder().raw_decode(text, start)
    pos = len(text[:end - 1].rstrip())
    newline = "\r\n" if "\r\n" in text else "\n"
    indent = newline + "  " * depth if "\n" in text.rstrip() else ""
    closing = newline + "  " * (depth - 1) if not obj and indent and pos == end - 1 else ""
    return text[:pos] + ("," if obj else "") + indent + value + closing + text[pos:]


def _manifest(text, spec):
    obj = _json(text)
    try:
        bundles = obj["dsh"]["profile"]["bundles"]
        deps = obj.get("dependencies", {})
        others = [obj.get(k, {}) for k in ("devDependencies", "optionalDependencies", "peerDependencies")]
    except (TypeError, KeyError):
        raise ValueError("缺少 Desktop 的 dsh.profile.bundles，请先打开并完全退出一次 Desktop") from None
    if (not isinstance(bundles, list) or not all(isinstance(item, str) for item in bundles)
            or not all(isinstance(group, dict) for group in [deps, *others])
            or bundles.count(NAME) > 1 or any(NAME in group for group in others)
            or deps.get(NAME, spec) != spec):
        raise ValueError("Desktop 清单异常或存在同名插件冲突")
    if NAME not in bundles:
        text = _append(text, "bundles", json.dumps(NAME), 4)
        bundles.append(NAME)
    if NAME not in deps:
        entry = json.dumps(NAME) + ": " + json.dumps(spec, ensure_ascii=False)
        if "dependencies" in obj:
            text = _append(text, "dependencies", entry, 2)
        else:
            text = _append(text, None, '"dependencies": {' + entry + '}', 1)
        obj.setdefault("dependencies", {})[NAME] = spec
    if _json(text) != obj:
        raise ValueError("Desktop 清单合并校验失败")
    return text, bool(set(deps) - {NAME} or any(others))


def _lockfile(text, plugin, directory, other_plugins):
    """Edit only pnpm v9's root importer. Refuse unknown layouts instead of rebuilding."""
    conflict = "pnpm-lock.yaml 格式或同名依赖冲突，请先用 DSH 插件管理器检查"
    if text is None:
        if other_plugins:
            raise ValueError(conflict)
        text = EMPTY_LOCK
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    keys = [line.rstrip() for line in lines]
    if (keys[:1] != ["lockfileVersion: '9.0'"] or keys.count("importers:") != 1
            or "  excludeLinksFromLockfile: true" in keys):
        raise ValueError(conflict)
    start = keys.index("importers:") + 1
    end = next((i for i in range(start, len(keys)) if keys[i] and not keys[i].startswith(" ")), len(keys))
    roots = [i for i in range(start, end) if re.match(r"^  \S", keys[i])]
    if len(roots) != 1 or keys[roots[0]] not in ("  .:", "  .: {}"):
        raise ValueError(conflict)
    root = roots[0]
    if keys[root] == "  .: {}":
        if other_plugins or any(keys[root + 1:end]):
            raise ValueError(conflict)
        lines[root] = "  .:" + nl
    fields = [i for i in range(root + 1, end) if keys[i].startswith("    dependencies:")]
    if len(fields) > 1 or (fields and keys[fields[0]] != "    dependencies:"):
        raise ValueError(conflict)
    pos = fields[0] + 1 if fields else root + 1
    spec = "link:" + plugin.as_posix()
    version = "link:" + Path(os.path.relpath(plugin, directory)).as_posix()

    def scalar(s):
        return json.dumps(s, ensure_ascii=False) if re.search(r"[:#]\s|\s#|[\r\n]", s) else s

    row = ["      " + NAME + ":", "        specifier: " + scalar(spec), "        version: " + scalar(version)]
    name_field = re.compile(r"""^\s*['"]?""" + re.escape(NAME) + r"""['"]?\s*:""")
    found = [i for i, key in enumerate(keys) if name_field.match(key)]
    if found:
        i = found[0]
        if (len(found) != 1 or not fields or i < pos or i >= end or keys[i:i + 3] != row
                or (i + 3 < end and keys[i + 3].startswith("       "))
                or any(re.match(r"^    \S", key) for key in keys[pos:i])):
            raise ValueError(conflict)
        return text
    if not lines[pos - 1].endswith("\n"):
        lines[pos - 1] += nl
    lines[pos:pos] = [s + nl for s in ([] if fields else ["    dependencies:"]) + row]
    return "".join(lines)


def _read(path):
    if path.is_symlink() or path.exists() and not path.is_file():
        raise ValueError(f"{path.name} 必须是普通文件")
    return path.read_bytes().decode("utf-8") if path.exists() else None


def _plugin():
    plugin = ROOT / "integrations/dsh/equity-presets"
    if plugin.resolve() != plugin or not plugin.is_dir():
        raise ValueError("缺少本地插件目录或目录为软链接")
    package = _json(_read(plugin / MANIFEST) or "{}")
    try:
        valid = (package["name"] == NAME and package["dsh"]["bundle"]["patch"] == "./" + PATCH
                 and package["exports"]["."] == "./index.mjs")
    except (KeyError, TypeError):
        valid = False
    if not valid or not _read(plugin / PATCH) or not _read(plugin / "index.mjs"):
        raise ValueError("本地插件包名不符或文件缺失")
    return plugin


def _plan(profile, plugin):
    link = profile / "node_modules" / NAME
    dirs = [ROOT / "data" / item for item in DATA_DIRS]
    for path in (profile.parent, profile, link.parent, ROOT / "data", *dirs):
        if path.is_symlink() or path.exists() and not path.is_dir():
            raise ValueError(f"{path.name} 不是安全的普通目录")
    if link.is_symlink():
        if link.resolve() != plugin:
            raise ValueError("同名插件已指向其他目录")
    elif link.exists():
        raise ValueError("node_modules 中已存在同名文件或目录")
    manifest = _read(profile / MANIFEST)
    if manifest is None:
        raise ValueError("请先打开一次 DSH Desktop 完成初始化，再完全退出后重试")
    old = {MANIFEST: manifest, LOCK: _read(profile / LOCK), PATCH: _read(profile / PATCH)}
    updated, others = _manifest(manifest, "link:" + plugin.as_posix())
    new = {LOCK: _lockfile(old[LOCK], plugin, profile, others),
           PATCH: _migrate(old[PATCH]) if old[PATCH] is not None else None, MANIFEST: updated}
    changes = {profile / k: (old[k], v) for k, v in new.items() if v != old[k]}
    return changes, None if link.is_symlink() else link, [p for p in dirs if not p.exists()]


def _probe(dsh, plugin):
    # Only run pnpm against a throwaway profile with this local dependency. Never
    # give it the user's registry, lifecycle hooks, plugin set or private patch.
    scratch = ROOT / "tmp"
    if scratch.is_symlink():
        raise ValueError("项目 tmp 不能是软链接")
    scratch.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="desktop-install-", dir=scratch) as tmp:
        home = Path(tmp) / ".dsh"
        mirror = home / "profiles/desktop"
        mirror.mkdir(parents=True)
        (mirror / MANIFEST).write_text('{"name":"dsh-profile-desktop","private":true,"dsh":{"profile":{"bundles":[]}}}')
        (mirror / "pnpm-workspace.yaml").write_text("packages:\n  - .\n\nnodeLinker: hoisted\nautoInstallPeers: false\n")
        env = {"HOME": tmp, "DSH_HOME": str(home), "TMPDIR": tmp, "PATH": os.environ["PATH"],
               "DSH_PRIMARY_RUNTIME": "", "CI": "true"}
        cmd = [dsh, "plugin", "--profile", "desktop", "add", "link:" + plugin.as_posix(),
               "--offline", "--ignore-scripts"]
        if sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").exists():
            cmd[:0] = ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)(deny network*)"]
        result = subprocess.run(cmd, env=env, cwd=tmp, stdin=subprocess.DEVNULL, capture_output=True, timeout=90, check=False)
        if result.returncode or any(_plan(mirror, plugin)[:2]):
            raise ValueError("DSH 离线插件安装验证失败，请核对 dsh 版本及本地插件")


def _desktop_running():
    if sys.platform == "darwin":
        # Only the GUI registers with Launch Services. dsh CLI and SDK use the same executable.
        return bool(subprocess.check_output(
            ["/usr/bin/lsappinfo", "find", "bundleID=com.deepseek.dsh"], timeout=5).strip())
    names = subprocess.check_output(["ps", "-ax", "-o", "comm="], timeout=5, text=True).splitlines()
    return any(Path(s.strip()).name in ("deepseek-harness", "deepseek-harnes", "DeepSeek Harness") for s in names)


def _write(path, text):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(text.encode("utf-8"))
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _apply(home, plugin, plan):
    changes, link, dirs = plan
    profile = home / "profiles/desktop"
    if changes:
        upper = home / "backups"
        if upper.is_symlink():
            raise ValueError("备份目录不能是软链接")
        upper.mkdir(mode=0o700, exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix=NAME + "-", dir=upper))
        for path, (old, _) in changes.items():
            if old is not None:
                _write(backup / path.name, old)
        print("原配置已备份至", backup)
    # Roll back each successful operation in reverse order, even if another undo fails.
    with ExitStack() as rollback:
        for directory in [ROOT / "data", *dirs, profile / "node_modules"]:
            if not directory.exists():
                directory.mkdir(mode=0o700)
                rollback.callback(directory.rmdir)
        if link:
            link.symlink_to(os.path.relpath(plugin, link.parent), target_is_directory=True)
            rollback.callback(link.unlink)
        for path, (old, updated) in changes.items():
            if _read(path) != old:
                raise ValueError("安装期间配置已改变，请重试")
            _write(path, updated)
            if old is None:
                rollback.callback(path.unlink)
            else:
                rollback.callback(_write, path, old)
        if any(_plan(profile, plugin)):
            raise ValueError("安装后核对失败")
        rollback.pop_all()


def setup(args):
    home = args.dsh_home.expanduser().resolve()
    profile = home / "profiles/desktop"
    plugin = _plugin()
    dsh = shutil.which("dsh")
    if not dsh:
        raise ValueError("未找到 dsh，请安装 DSH Desktop 并启用命令行工具")
    plan = _plan(profile, plugin)
    changes, link, dirs = plan
    if not any(plan):
        print("DSH Desktop 本地插件及项目数据目录已就绪")
        return 0
    print("待更新", "、".join([p.name for p in changes] + ([NAME + " 软链"] if link else [])
                         + ["data/" + p.name for p in dirs]))
    print("安装前请完全退出 DSH Desktop，安装后重新打开。")
    if args.check or args.dry_run:
        return 1 if args.check else 0
    # A custom DSH_HOME may be the actual running Desktop, too. Only a
    # separately specified offline profile may be changed during a session.
    configured_home = os.environ.get("DSH_HOME")
    active_home = home == (Path.home() / ".dsh").resolve() or (
        configured_home and home == Path(configured_home).expanduser().resolve())
    if active_home and _desktop_running():
        raise ValueError("DSH Desktop 仍在运行，请完全退出后再安装")
    # Use the same exclusive lock and PID format as dsh plugin.
    lock = profile / "package.json.lock"
    try:
        fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ValueError("Desktop 配置正在被其他进程使用，请稍后重试") from None
    owner = os.fstat(fd)
    try:
        with os.fdopen(fd, "w") as out:
            out.write(f"{os.getpid()}\n")
        if changes or link:
            _probe(dsh, plugin)
        if not os.path.samestat(owner, lock.lstat()) or _plan(profile, plugin) != plan:
            raise ValueError("配置或文件锁已变动，请重新检查")
        if active_home and _desktop_running():
            raise ValueError("DSH Desktop 已启动，请完全退出后再安装")
        _apply(home, plugin, plan)
    finally:
        if lock.exists() and os.path.samestat(owner, lock.lstat()):
            lock.unlink()
    print("安装完成，重新打开 DSH Desktop 后生效。")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="离线安装 DSH Desktop 本地插件（请先完全退出 Desktop）",
                                     allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="只读检查，尚未安装返回 1")
    mode.add_argument("--dry-run", action="store_true", help="只读预览安装和迁移范围")
    parser.add_argument("--dsh-home", type=Path, default=os.environ.get("DSH_HOME") or Path.home() / ".dsh",
                        help="DSH 根目录，默认读取 DSH_HOME 或 ~/.dsh")
    try:
        return setup(parser.parse_args(argv))
    except (OSError, subprocess.SubprocessError, UnicodeError, RuntimeError):
        print("安装失败，请检查目录权限、DSH 运行环境及配置编码。", file=sys.stderr)
    except ValueError as exc:
        print("安装失败，" + str(exc), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
