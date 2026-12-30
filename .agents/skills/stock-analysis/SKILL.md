---
name: stock-analysis
description: 研究具体股票或策略筛出的候选公司，通过 analyze 联合核对财报、同业、公告与估值情景，评估新证据、反证、冲突和后续观察条件。
---

# 股票分析

**工作台要点**　先区分披露事实与研究判断；给出正反依据、失效条件、需补材料与未来复核日。未做策略验证时区间涨跌只作走势描述。

先确定证券代码、上市地、股份类别、币种和资料截止时点。只问方法就说明步骤。已有候选清单时保留筛选日期及规则，避免用后来披露的信息解释当时的信号。

## 接收策略研究的候选名单

候选来自 `screen` 或 `validate` 时，使用 README 的“候选股票联合研究”流程。直接传入完整结果或其留档，核对选股日、规则、名单和指纹。不要从样本外盈亏反推当时应研究的标的。涉及重新选股或样本外检验时使用 `strategy-research`。

在工作台中按可用权限查询真实资料，缺少行情或披露证据时说明缺口。命令行联合研究需将 `PLAN` 和 `BRIEF` 分别指向核对过的选股计划和研究配置。

```sh
python3 -B -m equity_agent_lab screen --plan "$PLAN" --online |
  python3 -B -m equity_agent_lab analyze --selection - --brief "$BRIEF" --online
```

复核以下内容。

1. 明确报告期、公告起点和研究日。默认用选股日，之后跟踪须另列新日期。程序按研究日前一自然日截止。缺历史版本时保留缺口，不用后来修订的数字解释当时的判断。
2. 逐只核对 `companies` 的 `status`、`conflicts` 和 `gaps`。将 `financials.evidence` 对照正式报表和附注，检查累计口径、一次性项目及现金支持。用 `industry.evidence` 定位同业财报，核实分类来源和分母。不要把一两家公司的中位数当成行业整体。
3. 从 `disclosures.events` 回到原件，核实修订与实施进度。标题只能用于定位。复核 `valuation.sources` 和 `assumptions`，企业类型未知、财务冲突未解或缺少假设时不补估值。不要给金融企业套用企业现金流 DCF。
4. 交付时对每个判断记录支持证据及其日期、可定位的来源、反面证据或替代解释、未决冲突、失效条件和下一步验证点。区分已核事实、程序推算和模型假设。即使状态为 `review_required` 也需完成原件复核。只在用户要求留档时使用 `--save`。

## 定期跟踪与复核

已有研究任务时用 `run --job` 单次执行。跟踪原名单使用已保存的 `selection`，重新筛选才使用 `plan`。核实 `as_of`、报告期和公告窗口，跨期时重新确认财务与模型依据。比较两次研究时先用 `history --method joint-review-v1` 选取记录，再用 `compare` 核对同业口径、公告索引变化、财务证据、未决冲突和可比估值。索引缺失或窗口变化不能证明撤回公告。单次跟踪不授权后台调度，启停与保存遵循项目 AGENTS.md。

## 单项研究与原件复核

沪深 A 股研究优先用 `eal_stock_lookup` 核对简称和代码，用 `eal_stock_research` 按需查询。单项行情选 `quote`，综合分析选 `brief`，历史区间选 `overview`，公告原件定位选 `originals`。Desktop 从仓库根目录运行 `.venv/bin/python -B -m equity_agent_lab.workbench.research_cli` 的 `stock_lookup --name "$NAME"` 或 `stock_research --symbol "$SYMBOL" --scope "$SCOPE"`。工作台只用获准工具。需要原始字段或价格序列的终端任务可另用 `python3 -B -m equity_agent_lab query`。只查询任务所需部分，按 README 示例传参，读取警告和时间字段。仓库内的专项 Skill 用于专业口径、原件及未覆盖的市场。工具不可用时从公开原件或用户材料核实，缺证据的部分留空并解释影响。

- 现价用 `query quote`，核对行情自身时间、交易状态和双源情况。区间统计用 `query history` 的 `--format series` 通过管道传给 `python3 -B -m equity_agent_lab summarize`。其他行情或资料用 `investing-market-data` 补充。单条价格序列只反映标的表现，涉及策略但未执行模拟时明确写“未回测”。
- 财报及事件用 `query financials` 取单期摘要，`query announcements` 定位原件。检查公告截断标记，配合 `investing-company-research` 查正式披露与更正稿。核实变化、影响路径和替代解释，区分公告日与报告期。
- 同业与产业链比较用 `investing-industry-research`。对齐业务、地区、时间和分母，避免将板块共同波动归因于公司事件。
- 请求估值时用 `investing-valuation` 先判断适用性。仅在问题涉及合约或对冲时使用 `investing-commodity-futures` 或 `investing-options`。

关键事实尽量交叉核实两份独立证据。同源转载只算一次。可比数字相差超过 1% 时回原件检查单位和口径，未解决就保留冲突。交付结论、来源与日期、反面证据、判断失效条件和下次观察点。按需保存最终报告，排除原始响应和附件。
