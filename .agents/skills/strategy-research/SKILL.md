---
name: strategy-research
description: 将股票策略想法转成可检验的交易规则与实验计划，设计样本外检验，或分析已有回测结果。用于检验历史表现、比较策略、解释收益和回撤。
---

# 策略研究

1. 将假设改写为可证伪的条件。确定股票池的历史口径、信号可见时间、成交时点、退出条件、仓位、成本和基准。列明会改变结果的待定参数。
2. 在看结果前划分训练期与样本外区间，固定参数版本和拒绝条件。收盘信号最早在下个可交易时点执行。检查停牌、涨跌停、退市、成分股变更及复权。财务因子按实际披露时间进入样本。
3. 只做方案时不取数。沪深 A 股优先使用项目的 `query history`、`query financials --period … --as-of …` 与 `query announcements`。看清前复权基准是否会变化、披露和更新日期是否满足截止日。对停牌、缺行或截断不自动填补。按需用 `investing-market-data` 补证，原始序列不留存。
4. 先核对仓库现有命令。根目录的 `python3 -B -m equity_agent_lab summarize` 从标准输入接收单条收盘序列，计算区间涨跌和最大回撤。输入格式见 `examples/synthetic.json`。这个命令没有订单、持仓和费用模拟。没有匹配的回测引擎或输入时，交付规则、实验设计、所缺条件并标注“未回测”，不能用标的涨跌代替策略收益。
5. 解释已有实验时，区分样本内外，比较基准、费用和参数扰动，找出失效条件。保存实验时只保留规则版本、参数、来源定位、输入指纹、结果与结论。数据修订导致指纹变化时单列新实验。

区间统计从仓库根目录运行，替换证券代码、区间和复权方式。保留标准错误的口径提示，管道任一端失败都停止。

```sh
set -o pipefail
python3 -B -m equity_agent_lab query history 600519.SH --start 2025-01-01 --end 2025-12-31 --adjustment forward --format series | python3 -B -m equity_agent_lab summarize
```
