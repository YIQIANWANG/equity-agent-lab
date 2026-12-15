"""Make local investing skills visible to DSH in this checkout only."""

import argparse
from pathlib import Path

SKILLS = (
    "investing-market-data",
    "investing-company-research",
    "investing-industry-research",
    "investing-valuation",
    "investing-options",
    "investing-commodity-futures",
)


def link_skills(source: Path, project: Path) -> int:
    target = project / ".dsh" / "skills"
    for directory in (target.parent, target):
        if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
            raise ValueError(f"目标必须是项目内的本地目录 {directory}")

    # Check the entire set before writing. Never replace a user's existing entry.
    pending = []
    for name in SKILLS:
        origin = (source / name).resolve()
        if not (origin / "SKILL.md").is_file():
            raise ValueError(f"缺少 {name}/SKILL.md，请检查 --source 指定的目录")
        link = target / name
        if link.is_symlink() and link.resolve() == origin:
            continue
        if link.is_symlink() or link.exists():
            raise ValueError(f"目标已被占用，保留原内容 {link}")
        pending.append((link, origin))

    target.mkdir(parents=True, exist_ok=True)
    for link, origin in pending:
        link.symlink_to(origin, target_is_directory=True)
    return len(pending)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path.home() / "agent-skills/personal/investing",
                        help="包含六个 investing-* 子目录的本地路径")
    try:
        added = link_skills(parser.parse_args().source.expanduser(), Path(__file__).resolve().parents[1])
        print(f"本地投资 Skill 已链接 {len(SKILLS)} 项，本次新增 {added} 项。")
    except (ValueError, OSError) as error:
        parser.error(str(error))
