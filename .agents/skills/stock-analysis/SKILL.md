---
name: stock-analysis
description: 围绕具体股票综合分析公司、行业和事件，评估新证据是否改变已有判断，或研究策略筛出的候选公司。适合需要跨来源论证、反证和后续观察条件的任务。
---

# 股票分析

先确定证券代码、上市地、股份类别、币种和资料截止时点。只问方法就说明步骤。已有候选清单时保留筛选日期及规则，避免用后来披露的信息解释当时的信号。

候选来自 `screen` 或 `validate` 时，核对 `as_of`、`selected`、`evidence` 及 `unavailable`，验证结果中的名单位于 `selection` 下。区分因子入选、实际成交和公司研究结论。涉及重新选股或样本外检验时使用 `strategy-research` 的流程。

沪深 A 股从仓库根目录使用 `python3 -B -m equity_agent_lab query`。只查询任务所需部分，按 README 示例传参，读取警告和时间字段。个人专项 Skill 用于专业口径、原件及未覆盖的市场。缺少本机扩展时从公开原件或用户材料核实，缺证据的部分留空并解释影响。

- 现价用 `query quote`，核对行情自身时间、交易状态和双源情况。区间统计用 `query history` 的 `--format series` 通过管道传给 `python3 -B -m equity_agent_lab summarize`。其他行情或资料用 `investing-market-data` 补充。单条价格序列只反映标的表现，涉及策略但未执行模拟时明确写“未回测”。
- 财报及事件用 `query financials` 取单期摘要，`query announcements` 定位原件。检查公告截断标记，配合 `investing-company-research` 查正式披露与更正稿。核实变化、影响路径和替代解释，区分公告日与报告期。
- 同业与产业链比较用 `investing-industry-research`。对齐业务、地区、时间和分母，避免将板块共同波动归因于公司事件。
- 请求估值时用 `investing-valuation` 先判断适用性。仅在问题涉及合约或对冲时使用 `investing-commodity-futures` 或 `investing-options`。

关键事实尽量交叉核实两份独立证据。同源转载只算一次。可比数字相差超过 1% 时回原件检查单位和口径，未解决就保留冲突。交付结论、来源与日期、反面证据、判断失效条件和下次观察点。按需保存最终报告，排除原始响应和附件。
