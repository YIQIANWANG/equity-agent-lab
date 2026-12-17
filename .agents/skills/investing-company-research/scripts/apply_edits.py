#!/usr/bin/env python3
"""多文件批量精确替换器：JSON 配置 (old, new, expected) 断言替换 + 残留报告。

用法:
    python3 apply_edits.py edits.json

edits.json 格式:
{
  "文件路径": [["old 文本", "new 文本", 期望出现次数], ...],
  ...
}

规则:
- 期望出现次数为 null 时跳过 count 检查（仍会替换所有出现）
- 找不到 old 或 count 不符 -> 打印警告，不中断其他替换
- 全部按 UTF-8 处理；替换所有出现（expected 用于防误伤：
  同一 old 出现多次且 expect=1 会告警，提示可能误伤）
- 文件路径不存在 -> 报错并跳过

报告快照更新建议分批迭代:
1) 第一批主锚点（收盘价/PE/市值/股息率）——精确到行的唯一片段
2) 第二批表格行与评价句（第一批的残留扫描发现）
3) 第三批漏网数字
每批跑完后全量扫描旧数字残留，逐条定性（历史收盘记录可保留，
「当前价」表述必须改）——不要一刀切全改或全留。
"""
import json
import sys


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)
    with open(sys.argv[1], encoding="utf-8") as f:
        cfg = json.load(f)
    for path, edits in cfg.items():
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except FileNotFoundError:
            print(f"[{path}] FILE NOT FOUND")
            continue
        problems = []
        for old, new, expect in edits:
            cnt = text.count(old)
            if cnt == 0:
                problems.append(f"NOT FOUND: {old[:55]}...")
            elif expect is not None and cnt != expect:
                problems.append(f"COUNT {cnt}!={expect}: {old[:55]}...")
            text = text.replace(old, new)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        status = "OK" if not problems else f"{len(problems)} PROBLEMS"
        print(f"[{path}] {status}")
        for p in problems:
            print("   " + p)


if __name__ == "__main__":
    main()
