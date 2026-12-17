"""Check local release metadata, prepare a stable version, or print release notes."""
import argparse
from datetime import date
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

ROOT = Path(__file__).absolute().parents[1]
PROJECT = "pyproject.toml"
PACKAGE = "frontend/package.json"
LOCK = "frontend/package-lock.json"
LOG = "CHANGELOG.md"
STABLE = r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}"


def _version(value):
    if not isinstance(value, str) or not re.fullmatch(STABLE, value):
        raise ValueError("版本号应为 X.Y.Z，例如 0.2.0")
    return tuple(map(int, value.split(".")))


def _read(root):
    files = [root / name for name in (PROJECT, PACKAGE, LOCK, LOG)]
    if any(p.is_symlink() for p in (root, root / "scripts", Path(__file__), root / "frontend", *files)):
        raise ValueError("发布路径不能包含软链接")
    if not all(p.is_file() for p in files):
        raise ValueError("项目版本清单或更新日志缺失")
    return {str(p.relative_to(root)): p.read_bytes().decode("utf-8") for p in files}


def _project_version(text):
    # The project's literal [project] version works on Python 3.9 without a TOML dependency.
    tables = list(re.finditer(r"(?m)^[ \t]*\[project\][ \t]*(?:#.*)?\r?$", text))
    if len(tables) != 1:
        raise ValueError("pyproject.toml 需要唯一的 [project] 表")
    start = tables[0].end()
    section = re.split(r"(?m)^[ \t]*\[", text[start:], maxsplit=1)[0]
    rows = list(re.finditer(r"(?m)^[ \t]*version[ \t]*=[ \t]*(.*)$", section))
    if len(rows) != 1:
        raise ValueError("请核对 [project] 下的唯一版本号")
    field = re.fullmatch(r"""(["'])([^"']+)\1[ \t]*(?:#.*)?\r?""", rows[0][1])
    if not field:
        raise ValueError("请使用独立的 version 字符串字段")
    return field[2], start + rows[0].start(1) + field.start(2)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("JSON 清单包含重复字段")
    return result


def _npm_versions(text, lock):
    data = json.loads(text, object_pairs_hook=_unique)
    try:
        return [data["version"], data["packages"][""]["version"]] if lock else [data["version"]]
    except (KeyError, TypeError):
        raise ValueError("前端版本字段缺失") from None


def _offsets(files):
    current, pos = _project_version(files[PROJECT])
    _version(current)
    offsets = {PROJECT: [pos]}
    for name in (PACKAGE, LOCK):
        text = files[name]
        if any(v != current for v in _npm_versions(text, name == LOCK)):
            raise ValueError("Python、前端与锁文件版本不一致，请先核对")
        # Map version values to offsets through JSON parsing. Preserve formatting
        # and leave every dependency untouched, even if its version is identical.
        pattern = r'"version"\s*:\s*"(' + re.escape(current) + r')"'
        tagged = re.sub(pattern, lambda m: f'"version":{m.start(1)}', text)
        offsets[name] = _npm_versions(tagged, name == LOCK)
        if not all(type(i) is int for i in offsets[name]):
            raise ValueError("无法定位前端版本字段")
    return current, offsets


def _has_content(section):
    prose = re.sub(r"(?ms)<!--.*?-->|^#{1,6}[ \t]+[^\n]*|^\[[^]\n]+\]:[^\n]*", "", section)
    return bool(re.search(r"\w", prose))


def _changelog(text, current):
    headings = list(re.finditer(r"(?m)^##[ \t]+([^\r\n]*)", text))
    if not headings or headings[0][1].strip() != "[Unreleased]":
        raise ValueError("更新日志须以 ## [Unreleased] 作为首个二级标题")
    sections = [text[h.end():end].strip() for h, end in zip(headings, [h.start() for h in headings[1:]] + [len(text)])]
    previous = None
    for heading, notes in zip(headings[1:], sections[1:]):
        match = re.fullmatch(rf"\[({STABLE})\] - ([0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}})", heading[1].strip())
        if not match or not _has_content(notes):
            raise ValueError("每个发布版本都需要 ## [X.Y.Z] - YYYY-MM-DD 标题和更新内容")
        number, day = _version(match[1]), date.fromisoformat(match[2])
        if previous is None and match[1] != current:
            raise ValueError("最近的发布版本与清单不一致")
        if previous and (number >= previous[0] or day > previous[1]):
            raise ValueError("版本不能重复，版本号与发布日期须从新到旧排列")
        previous = number, day
    return headings[0].end(), sections


def _apply(root, original, updated):
    scratch = root / "tmp"
    if scratch.is_symlink():
        raise ValueError("项目 tmp 不能是软链接")
    scratch.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="release-", dir=scratch) as temp:
        staged, previous = {}, {}
        for name in updated:
            for group, data, prefix in ((staged, updated, "new"), (previous, original, "old")):
                path = Path(temp) / (prefix + Path(name).name)
                path.write_bytes(data[name].encode("utf-8"))
                path.chmod((root / name).stat().st_mode & 0o777)
                group[name] = path
        expected = original.copy()
        written = []
        try:
            for name in updated:
                if _read(root) != expected:
                    raise ValueError("版本清单或日志已被修改，请重新预览")
                os.replace(staged[name], root / name)
                written.append(name)
                expected[name] = updated[name]
        except (OSError, ValueError) as exc:
            unresolved = []
            for name in reversed(written):
                path = root / name
                try:
                    if (root.is_symlink() or path.parent.is_symlink() or path.is_symlink()
                            or not path.is_file() or path.read_bytes() != updated[name].encode("utf-8")):
                        unresolved.append(name)
                        continue
                    os.replace(previous[name], path)
                except OSError:
                    unresolved.append(name)
            if unresolved:
                raise ValueError("发布准备中断，以下文件未自动恢复，请检查 " + "、".join(unresolved)) from exc
            raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("check", help="只读检查清单和更新日志")
    actions.add_parser("notes", help="输出最近发布的说明")
    prepare = actions.add_parser("prepare", help="预览下一版本", allow_abbrev=False)
    prepare.add_argument("version")
    prepare.add_argument("--apply", action="store_true", help="写入本地版本清单和更新日志")
    args = parser.parse_args(argv)
    try:
        files = _read(ROOT)
        current, offsets = _offsets(files)
        pos, sections = _changelog(files[LOG], current)
        if args.action == "check":
            print(f"版本 {current}，四处版本与更新日志校验通过。")
        elif args.action == "notes":
            if len(sections) < 2:
                raise ValueError("尚无发布版本，请先准备版本")
            print(sections[1])
        else:
            if _version(args.version) <= _version(current):
                raise ValueError("新版本必须高于当前版本")
            if not _has_content(sections[0]):
                raise ValueError("Unreleased 缺少实际更新内容")
            updated = files.copy()
            for name, positions in offsets.items():
                text = files[name]
                for i in sorted(positions, reverse=True):
                    text = text[:i] + args.version + text[i + len(current):]
                updated[name] = text
            log = files[LOG]
            newline = "\r\n" if "\r\n" in log else "\n"
            heading = f"## [{args.version}] - {date.today().isoformat()}"
            updated[LOG] = log[:pos] + newline * 2 + heading + log[pos:]
            _offsets(updated)
            _changelog(updated[LOG], args.version)
            if args.apply:
                _apply(ROOT, files, updated)
            print(f"{'已写入' if args.apply else '预览，未写入'} {current} → {args.version}")
            print(heading + "\n\n" + sections[0])
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
