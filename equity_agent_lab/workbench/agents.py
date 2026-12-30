"""Discover trusted project roles. The only executable capabilities are declared by the research CLI."""
import json
import re
from pathlib import Path

from . import research_cli

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_AGENT = "investment-assistant"
TOOLS = tuple(research_cli.TOOLS)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("角色配置包含重复字段")
    return result


def _text(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("角色定义和提示词必须是项目内的普通文件")
    meta = path.stat()
    if meta.st_nlink != 1 or meta.st_size > 16384:
        raise ValueError("角色文件有额外硬链接或超过 16 KiB")
    value = path.read_text(encoding="utf-8").strip()
    if not value or any(not c.isprintable() and c not in "\n\t" for c in value):
        raise ValueError("角色文件为空或含控制字符")
    return value


def _names(values):
    return (isinstance(values, list) and all(isinstance(v, str) for v in values)
            and len(values) == len(set(values)))


def catalog(root=ROOT):
    """Read fresh definitions for a new turn. Never resolve a path from a client ID."""
    directory = Path(root) / "agents"
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("缺少项目角色目录或目录被重定向")
    agents, labels = {}, set()
    for folder in sorted(directory.iterdir()):
        if folder.is_symlink():
            raise ValueError("角色目录不允许链接")
        if not folder.is_dir():
            continue
        try:
            role = json.loads(_text(folder / "preset.yml"), object_pairs_hook=_unique)
        except (json.JSONDecodeError, RecursionError) as error:
            raise ValueError("请使用 JSON 兼容的 YAML 角色配置") from error
        name = folder.name
        if (not isinstance(role, dict) or set(role) != {"id", "label", "children", "tools"}
                or not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", name) or len(name) > 48
                or role["id"] != name or name in agents):
            raise ValueError("角色字段、标识或目录名无效")
        label = role["label"]
        if (not isinstance(label, str) or not label.isprintable() or not 1 <= len(label) <= 32
                or label != label.strip() or label in labels):
            raise ValueError("角色名称无效或重复")
        if (not _names(role["tools"]) or not role["tools"] or set(role["tools"]) - set(TOOLS)
                or not _names(role["children"])):
            raise ValueError("角色工具或子角色清单无效")
        agents[name] = dict(role, prompt=_text(folder / "prompt.md"))
        labels.add(label)
    if DEFAULT_AGENT not in agents:
        raise ValueError("缺少默认投研助手")

    checked = set()

    def visit(name, path):
        if name in path or name not in agents:
            raise ValueError("子角色缺失或循环引用")
        if name in checked:
            return
        for child in agents[name]["children"]:
            visit(child, path | {name})
            if set(agents[child]["tools"]) - set(agents[name]["tools"]):
                raise ValueError("子角色工具超出上级权限")
        checked.add(name)

    for name in agents:
        visit(name, set())
    # Use the declared role order in both the workbench and the Desktop bundle.
    order = [DEFAULT_AGENT, *agents[DEFAULT_AGENT]["children"]]
    return {name: agents[name] for name in order} | agents
