---
name: strategy-research
description: 把股票策略写成版本化 JSON，执行沪深 A 股单标的日线回测，核对成交、费用和回撤。也用于设计样本外实验或解释已有回测。
---

# 策略研究

1. 将假设改写为可证伪的条件。确定股票池的历史口径、信号可见时间、成交时点、退出条件、仓位、成本和基准。列明会改变结果的待定参数。
2. 在看结果前划分训练期与样本外区间，固定参数版本和拒绝条件。收盘信号最早在下个可交易时点执行。检查停牌、涨跌停、退市、成分股变更及复权。财务因子按实际披露时间进入样本。
3. 只做方案时不取数。执行前按仓库 `README.md` 的“策略定义与回测”和 `strategies/three-down.json` 核实规则。入场条件取交集，出场条件取并集。不要把不支持的规则悄悄删掉或改成相近条件。缺少必要能力或数据时列出缺口并标注“未回测”。
4. 从仓库根目录用 `backtest` 执行，指定标的和区间时由 M1 获取不复权日线。离线输入须为完整的 `query history` JSON。遇到缺行先查停复牌公告，只对明确确认的日期提供 `--suspended`。按需用 `investing-market-data` 复核公司行为。不要把原始序列写入对话、文件或日志。
5. 交付时列出命令、版本、资金和费用假设、实际区间、净收益、回撤、成交笔数、拒单原因和期末持仓。标明 `pending` 未成交，胜率只基于已平仓交易。看清警告与适用边界，区分样本内外。仅在用户要求留档时用 `--save`。输入指纹变化要单列新结果。

按请求选择一条命令。第一条验证合成样本，第二条需替换成用户的策略、代码和区间。

```sh
python3 -B -m equity_agent_lab backtest --strategy strategies/three-down.json --stdin < examples/backtest.json
python3 -B -m equity_agent_lab backtest --strategy strategies/three-down.json --symbol 000001.SZ --start 2026-10-01 --end 2026-12-14
```

与策略无关的标的价格涨跌、回撤可用 `query history --format series` 管道接 `summarize`。这两个命令没有执行买卖模拟。
