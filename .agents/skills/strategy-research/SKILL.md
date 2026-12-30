---
name: strategy-research
description: 把股票策略写成版本化 JSON，执行沪深 A 股回测、多股票选股、基准比较和样本外验证，复跑周期研究任务并比较历史结果。
---

# 策略研究

1. 将假设改写为可证伪的条件。确定股票池的历史口径、信号可见时间、成交时点、退出条件、仓位、成本和基准。列明会改变结果的待定参数。
2. 在看结果前划分训练期与样本外区间，固定参数版本和拒绝条件。收盘信号最早在下个可交易时点执行。检查停牌、涨跌停、退市、成分股变更及复权。财务因子按实际披露时间进入样本。
3. 只做方案时不取数。执行前按仓库 `README.md` 的“策略定义与回测”核实规则。区分策略版本 `version` 和声明格式 `schema_version`，原格式 1 见 `examples/strategies/three-down.json`，格式 2 见 `examples/strategies/component-demo.json`。入场条件取交集，出场条件取并集。不要把不支持的规则悄悄删掉或改成相近条件。缺少必要能力或数据时列出缺口并标注“未回测”。
4. 使用本地策略文件时，从仓库根目录用 `backtest` 做单标的回测，指定标的和区间时由 M1 获取不复权日线。离线输入须为完整的 `query history` JSON。遇到缺行先查停复牌公告，只对明确确认的日期提供 `--suspended`。按需用 `investing-market-data` 复核公司行为。不要把原始序列写入对话、文件或日志。
5. 多股票研究按 README 的“多股票选股与样本外验证”准备计划。核对历史成员来源与预期数量、财报披露和更新日。用 `screen` 检查排名、落选原因及缺证成员，有 `unavailable` 时先解决缺口。选股本身不代表已经回测。仅对已核实的缺行填写 `suspended_dates`。
6. 用 `validate` 比较预先指定的候选策略。分开报告 `training` 和 `out_of_sample`，核对胜出策略、冻结指纹、价格指数与组合分红口径、超额收益和跟踪误差。说明固定名单、每只股票独立分配等额资金、样本外重置账户的假设。用样本外数据调过参数后须另留新区间。
7. 交付时列出命令、版本、资金和费用假设、实际区间、净收益、回撤、成交笔数、拒单原因和期末持仓。标明 `pending` 未成交，胜率只基于已平仓交易。仅在用户要求留档时用 `--save`。输入指纹变化要单列新结果。

组件策略须核对市场指数和均线、名单来源与可得日、动量窗口、入场、退出、仓位、风控及成交规则。组合的有效成员须全部符合每份策略的名单限制，指数过滤须与基准一致。单股离线启用指数时需在日线顶层附上逐日对齐的 `benchmark`。持仓时止损或止盈优先于普通退出，按收盘判断，次日开盘撮合。核对 `trigger`，区分委托顺延、取消、拒单和期末待执行，不把止损阈值当作成交价。

讨论工作台「策略实验室」的固定结果时，先注明行情来源、训练区间、样本外区间与基准。只按原成本的训练结果解释胜出版本。对比原成本和每边额外滑点下重新撮合的样本外结果，检查成交、拒单和待执行数。市场阶段按前一交易日基准涨跌幅划分，各组复合收益可能来自不连续日期。缺样本不能按零收益处理。勿据此回选参数或把重复查看当成新检验。锁定和运行需要用户在工作台分别确认。

验证工作台日线策略时，先用 `eal_strategies` 查询版本 ID，再用 `eal_stock_backtest` 验证指定区间。Desktop 在仓库根目录用 `.venv/bin/python -B -m equity_agent_lab.workbench.research_cli` 的 `strategies` 和 `stock_backtest --strategy-id "$ID" --symbol "$SYMBOL" --start "$START" --end "$END"`。缺少标的、版本或日期先补齐。工作台禁止直接执行命令。策略草稿只核对参数，不产生业绩。在线数据不足时明确写“未回测”，不要补造价格。

命令行环境下按请求选择一条命令。先核对证券代码、策略版本和区间。多股票命令中的 `PLAN` 应指向已核实历史成员和资料可得日的选股计划。

```sh
python3 -B -m equity_agent_lab backtest --strategy examples/strategies/three-down.json --symbol "$SYMBOL" --start "$START" --end "$END"
python3 -B -m equity_agent_lab screen --plan "$PLAN" --online
python3 -B -m equity_agent_lab validate --plan "$PLAN" --strategy examples/strategies/one-down.json --strategy examples/strategies/three-down.json --train-end "$TRAIN_END" --end "$END" --online
```

与策略无关的标的价格涨跌、回撤可用 `query history --format series` 管道接 `summarize`。这两个命令没有执行买卖模拟。

用户还要研究入选公司时，将本次 `screen` 或 `validate` 的完整输出通过管道交给 `stock-analysis` 的 `analyze --selection -`，已有留档时直接使用结果文件。不要摘抄代码重新组池。报告选股日、入选条件与名单指纹，区分历史研究和后续跟踪。只要求回测时无需查询公司资料。

## 周期任务与历史结果

按 README 的“周期执行与历史比较”选择命令。先用 `run --job` 复跑一次。区分固定复算和 `latest_close`，确认训练分界不移动。回看时用 `history` 取两条同类记录的指纹，按先后顺序传给 `compare`。核对口径警告、名单变更、训练指纹和样本外指标，再解释变化。退出码 1 时核对缺证，退出码 2 时按阶段定位。有留档时用 `history --method failure-v1` 查失败摘要。

调度只在用户明确要求时启停。先核对 `schedule preview` 和本机时区，未经授权不使用 `--save`，启停后用 `schedule status` 检查结果。
