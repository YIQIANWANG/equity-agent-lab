"""Exchange an explicitly selected final report with the local workbench."""
import argparse
import json
import os
import re
import sqlite3
import stat
from pathlib import Path

from pydantic import ValidationError

from .. import market
from ..backtest.data import fingerprint
from ..storage import publish_file
from . import reports
from .store import Store

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = Path("data/reports")
_INDEX = ("id", "title", "version", "symbol", "evidence_date", "updated")
_DETAIL = _INDEX + ("source", "summary", "excerpt", "graph", "digest")


def _directory():
    directory = ROOT / DIRECTORY
    if directory.parent.is_symlink() or directory.is_symlink():
        raise ValueError("报告目录不能是软链接")
    return directory


def _read(path):
    if path.parent != DIRECTORY or path.suffix.lower() != ".md":
        raise ValueError("请指定 data/reports/ 下的单个 Markdown 文件，使用相对路径和 .md 后缀")
    target = _directory() / path.name

    def opener(name, flags):
        return os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)

    with open(target, "rb", opener=opener) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("仅能保存普通文件，不接受链接")
        # At most four bytes per UTF-8 character and an optional BOM.
        limit = 4 * reports.MAX_DOCUMENT_CHARS + 3
        payload = stream.read(limit + 1)
    if len(payload) > limit:
        raise ValueError(f"报告正文最多 {reports.MAX_DOCUMENT_CHARS} 字")
    return payload.decode("utf-8-sig")


def _check_paths(values):
    if reports.has_private_path(values):
        raise ValueError("报告包含私人路径，请移除后重试")


def _project(row, fields):
    # Never project session context, prompts, model settings or unrelated records.
    item = {name: row[name] for name in fields if name in row}
    _check_paths(item)
    return item


def _save(args):
    document = {"title": args.title, "summary": args.summary, "source": args.source,
                    "evidence_date": args.evidence_date, "excerpt": _read(args.path)}
    if args.symbol is not None:
        document["symbol"] = market.parse_symbol(args.symbol).canonical
    _check_paths(document)
    # Identity follows the final text and metadata, never a filename or a session.
    key = fingerprint(["shared-report", document])
    row = reports.create_document(Store(ROOT), request_id=key, **document)
    return _project(row, _INDEX)


def _markdown(row):
    heading = [row.get("symbol"), f'v{row["version"]}', f'证据日 {row["evidence_date"]}']
    blocks = [f'# {row["title"]}', " · ".join(item for item in heading if item)]
    if row.get("summary") and not row["excerpt"].startswith(row["summary"]):
        blocks.extend(["## 简评", row["summary"]])
    blocks.append(row["excerpt"])
    if row.get("graph"):
        blocks.append("## 关系与依据")
        for edge in row["graph"]["edges"]:
            label = "推断" if edge["inferred"] else "原文"
            blocks.append(f'- {edge["from_name"]} → {edge["to_name"]}（{label}）'
                          f' {edge["relation"]} · {edge["evidence"]}')
    blocks.extend(["## 证据来源", row["source"], f'工作台文档 ID {row["id"]}'])
    return "\n\n".join(blocks) + "\n"


def _run(args):
    if Path.cwd() != ROOT:
        raise ValueError("请从项目根目录运行")
    if args.action == "save":
        return _save(args)
    if args.action != "list" and not re.fullmatch("[0-9a-f]{64}", args.id):
        raise ValueError("请使用 list 返回的完整文档 ID")
    with Store.read_only(ROOT) as store:
        if args.action == "list":
            rows = reports.list_reports(store) if store else []
            # A legacy title must not disclose its original path or hide unrelated documents.
            return [_project(row, _INDEX) for row in rows
                    if not row["deleted"] and not reports.has_private_path(row["title"])]
        if store is None:
            raise ValueError("找不到记录")
        row = _project(reports.get_active_report(store, args.id), _DETAIL)
        if args.action == "show":
            return row
        directory = _directory()
        directory.mkdir(mode=0o700, exist_ok=True)
        path = directory / (args.id + ".md")
        publish_file(path, _markdown(row).encode("utf-8"), "report-")
        return {"id": args.id, "path": str(path.relative_to(ROOT))}


def main(argv=None):
    parser = argparse.ArgumentParser(description="在项目根目录读写本机研究文档。保存或导出前须取得用户授权。")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="列出回收站外的文档版本")
    for name, help_text in (("show", "查看文档"), ("export", "导出至 data/reports/<ID>.md")):
        command = actions.add_parser(name, help=help_text)
        command.add_argument("id", help="完整文档 ID")
    save = actions.add_parser("save", help="将已核对的成品 Markdown 保存到工作台", allow_abbrev=False)
    save.add_argument("path", type=Path, help=f"data/reports/ 下的 UTF-8 .md 文件，正文最多 {reports.MAX_DOCUMENT_CHARS} 字")
    save.add_argument("--title", required=True, help="报告标题")
    save.add_argument("--summary", required=True, help="简评")
    save.add_argument("--source", required=True, help="证据来源定位")
    save.add_argument("--evidence-date", required=True, help="证据日期 YYYY-MM-DD")
    save.add_argument("--symbol", help="沪深 A 股代码")
    save.add_argument("--authorized", required=True, action="store_true", help="用户已明确授权保存该文档")
    try:
        result = _run(parser.parse_args(argv))
    except ValidationError:
        raise SystemExit(f"请核对标题、简评、来源及正文，字数上限依次为 160、2000、500、{reports.MAX_DOCUMENT_CHARS}") from None
    except UnicodeError:
        raise SystemExit("请使用 UTF-8 编码") from None
    except FileExistsError:
        raise SystemExit("目标文件已存在且不一致，已保留原文件") from None
    except (OSError, sqlite3.Error):
        raise SystemExit("无法读写本机报告，请检查文件、链接、权限和数据库状态") from None
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
        message = str(error) if isinstance(error, ValueError) else "文档记录异常，已停止操作"
        raise SystemExit(message) from None
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
