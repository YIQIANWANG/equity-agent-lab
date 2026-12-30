---
name: investing-market-data
description: 查行情、涨跌、历史价格、指数成分、基金净值和汇率，或采集公司公告原件、三表、产能、股东、分红、研报预期与事件证据。适合只要可核对的数据、来源或事实表。
license: MIT AND CC-BY-4.0
metadata:
  series: investing
  category: project
  author: hermes-curator
---

# 查行情和公司资料

**工作台要点**　核对简称、交易所、币种、行情自身时间、复权口径、缺行及双源差异。接口返回快不代表零延迟。

在 Equity Agent Lab 查询沪深 A 股时，工作台只用获准的 `eal_stock_lookup` 和 `eal_stock_research`。Desktop 优先在仓库根目录用 `.venv/bin/python -B -m equity_agent_lab.workbench.research_cli` 的 `stock_lookup` 和 `stock_research`。仅在需要其他市场或补充字段且获准执行时，以下辅助脚本以本文件所在目录为工作目录。按用户要看到的结果选择下列路径。只查交易价格无需下载年报，只取公告也无需计算估值。两者都需要时以证券代码、股份类别和有效日期对齐，分别保留原始证据。

## 价格、区间和市场对比

1. 先确认市场、证券代码、股份类别、币种、交易日和查询时点。名称有歧义时按上市地、证券全称和价格复核。截图对账还要核分项合计与总额，只处理用户提供并要求核对的内容。
2. 沪深 A/B 股、港股、美股快照用 `python3 -B scripts/qt_quote.py sh600519 sz000001 hk00700 usAAPL`，替换为目标代码，可只传一项。核对返回代码是否齐全、行情自身时间、开盘状态及涨跌对应交易日。接口返回快不代表行情无延迟。周末、盘前、休市和跨时区时写清最近有效时点，不能据此宣称实时。
3. 检查涨跌额、涨跌幅、昨收、日内高低与价格关系。布局不明、时间戳异常或批内缺项时回查原始响应并换独立来源。市值未能用股数验算时留空。即使通过，也要另查股本变动、ADR 换股比和多类股份。跨市场合计按各类股数、对应价格及同日汇率分别计入，列明折溢价分母。
4. 区间涨跌用日线收盘重算，写清起止交易日与复权口径，区分盘中和收盘极值。异动复盘同窗比较个股、同行或行业 ETF 及基准指数，再对照公告时间线。未核实的因果只列为待查。

| 需要补查 | 只读对应资料 |
|---|---|
| 原始字段、时间戳、GBK、ADS 比例、异常布局 | [行情字段](references/quote-fields.md)、[海外行情备用源](references/us-global-quote-endpoints.md) |
| 日线、分钟线、指数、基金净值、黄金、商品、跨市汇率和代码查找 | [历史序列与汇率](references/series-and-fx.md) |
| 指数成分权重、主题重合和回撤，或港股通资格 | [指数比较](references/index-comparison-workflow.md)、[港股通与南向持仓](references/hk-stock-connect-checks.md) |

交付快照或区间表，至少带代码、币种、起止或快照时点、价格口径、来源与异常。若用户问时效，区分行情时间、发布频率、网络耗时和实际可证的延迟。

## 公告、财务和业务事实

1. 确认公司主体、市场、合并范围、报告期和资料截止日。先找公司或交易所正式原件与更正稿，再用活动记录、数据接口、研报和媒体定位补证。区分预约、预告、快报和正式披露。空页面、空日期和搜索无结果均不能证明未披露。
2. A 股公告按 [检索与核对](references/filing-evidence.md) 从 `scripts/em_apis.py` 导入所需函数。它可搜东财新闻、公告，查巨潮 orgId、分页找公告和下载 PDF。它没有命令行采集入口。显式传入代码、交易所、期间和分页范围，核对标题、全文、页码、来源日期和附件。长公告回 PDF，新闻摘要不代替原件。
3. 关键数字至少找两份独立证据，统一期间、口径、单位和币种再比。超过 1% 的差异回原文定位，保留两值及原因，未解决就标冲突。程序验算可用 `python3 -B scripts/financial_rigor.py cross-validate --field 示例 --values '{"来源甲":100,"来源乙":100}'`，它只比较输入值。缺失、未披露、未查到和零分开。
4. 按问题返回原件链接、表格或证据清单。每项保留指标、原值、单位、期间、发布日期、出处及定位、推算过程和缺口。区分计划与投产、资源总量与权益量、回购方案与实施。传闻、券商预测和公司事实分栏，不能从零散报道直接判定技术壁垒或行业地位。

| 目标 | 按需展开 |
|---|---|
| 原文检索、公告缺页、新闻核实 | [公告渠道](references/announcement-retrieval.md)、[东财与巨潮](references/china-announcement-news-pipeline.md) |
| 三表历史、美国 SEC XBRL、费用和研发分母 | [财务字段](references/statement-fields.md)、[研发可比口径](references/rd-intensity-benchmarking.md)、[历史估值序列](references/historical-valuation-series.md) |
| 治理、持股变化、事件、预测、竞争证据 | [治理和事件](references/governance-and-events.md)、[研报及持仓接口](references/eastmoney-report-holdings-apis.md)、[竞争证据分级](references/moat-assessment-evidence.md) |
| 只看历史整理示例 | [产能与权益](references/ganfeng-lithium-2026.md)、[券商观点](references/huangshan-tourism-2026-broker-views.md)、[证据分层](references/envicool-2026.md) |

## 边界与自检

快照和事实表只回答用户指定的问题，不能代替完整财报解读、公司研究或估值结论。

离线运行 `python3 -B -m unittest discover -s scripts/tests -v`，覆盖解析规则与异常样本。历史示例和离线通过都不能证明当前数据有效。

行情材料改编自 hermes-curator 的 Stock Quote Endpoints 1.0.1（MIT），公司资料改编自同作者的《A股/港股公司数据收集》1.0.0（[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)）。数值校验测试沿用方木与 Hermes Agent 的财报工具回归用例（MIT）。本版重写入口、按任务拆分材料并统一脚本路径，各部分沿用原许可。
