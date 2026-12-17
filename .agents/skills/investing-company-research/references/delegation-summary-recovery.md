# delegate_task 摘要截断的恢复解析法

仅用于当前平台确实提供这种任务摘要、且获得对应任务授权的情况。优先使用平台自己的结果查询。`TASK_SUMMARY_DIR` 和 `TASK_STATE_DB` 仅在平台明确提供本任务相应路径、允许访问时由环境给出。不得猜测路径、遍历会话或读取无关数据。

## 症状

批量/单任务 delegate_task 返回时，长输出会被截断，消息里出现：

```
──────── [SUMMARY TRUNCATED] ────────
Showing 1,500 chars (head) + 500 chars (tail) of 7,810 total — trimmed to protect the parent's context window.
Full subagent output saved to: <本轮授权任务摘要目录>/subagent-summary-0-<timestamp>.txt
```

同时附带 `live_transcripts` 路径（`cache/delegation/live/deleg_<id>/task-N.log`，完整工具轨迹）。

## 恢复方法（一次脚本批量解析）

summary 文件是**单行/少行 JSON**（含转义的 markdown），直接用 read_file 会看到 4-5 行巨长内容。正确做法：Python 解析 JSON 提取结构化字段。

```python
import json

import os
base = os.path.join(os.environ["TASK_SUMMARY_DIR"], "")
files = {
    "任务A": "subagent-summary-0-<timestamp>.txt",
    "任务B": "subagent-summary-1-<timestamp>.txt",
}
for name, fn in files.items():
    with open(base + fn, "r", encoding="utf-8") as f:
        content = f.read()
    start = content.find("{")
    end = content.rfind("}")
    data = json.loads(content[start:end+1])   # 输出 schema 的字段就在这
    report = data.get("报告", "")              # 按 output_schema 的字段名取
    # 长报告分段打印：前 3000 字 + 后半段（int(len*0.42) 起），避免一次性撑爆上下文
```

## 要点

1. **字段名 = 你给子代理的 output_schema 里的属性名**（如 `报告`）；没有 schema 时找 `result`/`output` 等
2. 先 `print(len(report))` 再分段读——**一次只取需要的段落**，不要在上下文里塞整份 1 万字报告
3. 报告尾部通常有"数据缺口说明"（未查到清单）——这部分最有价值，别跳过
4. 需要中间段：`report[3000:6000]` 按需切片
5. live transcript 只在需要核查子代理是否真的联网/是否中途出错时读（文件大，按 tail 读）

## 补充渠道：未投递批次的先行恢复（state.db，2026-09 宁德时代实测）

批量任务未全部完成时（消息层未投递），**已完成任务的完整摘要已写进 `state.db`**——可先行恢复、不必等整批结束：

```python
import sqlite3, json
from pathlib import Path
import os
conn = sqlite3.connect(Path(os.environ["TASK_STATE_DB"]).resolve().as_uri() + "?mode=ro", uri=True)
row = conn.execute("SELECT state, result_json FROM async_delegations WHERE delegation_id='deleg_xxx'").fetchone()
rj = json.loads(row[1])
print(rj.get("partial"))          # True=还有子任务在跑
for r in rj["results"]:
    print(r["task_index"], r["status"], len(r.get("summary") or ""))
    # summary = 子代理完整最终输出（含 output_schema 的 JSON），不受消息层截断影响
```

- `state`：running/completed（整批级）；`result_json.results[].summary` 逐任务完整摘要
- delegation_id 从 `cache/delegation/live/deleg_*/manifest.json` 或 dispatch 返回里取
- 等待其余子代理期间可提前整合已完成部分——「交付门禁」约束的是对用户交付，内部整合不受限
- 日志尾部（`live/deleg_*/task-N.log`）若显示 `final status=completed` 而 manifest 仍写 running，以 state.db 为准

## 为什么需要

子代理自报"完成"不等于数据可靠——摘要截断恰恰逼你走一遍解析流程，顺便核对每份报告是否真的带了来源标注与"未查到"声明。解析时若发现子代理没按 output_schema 输出，立即知道任务 context 写得不够硬。
