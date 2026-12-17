---
name: investing-industry-research
description: 研究行业与产业链的市场规模、竞争、成本传导和利润分配，分析供需与景气变化，更新或审核行业报告。以行业或产业环节为对象，单家公司和商品合约另有入口。
license: MIT
metadata:
  series: investing
  category: project
  author: 方木, Hermes Agent
---

# 行业与产业链研究

先用一句话定义研究单元，包括谁在什么场景买什么、谁付钱、收入或成本在哪一环形成。公司可以作为份额、成本和商业模式的样本。研究对象限定在行业与产业环节。另有公司估值或合约交易需求时，清楚区分各项结论的证据和适用范围。

## 选择交付深度

| 目标 | 做法 |
|---|---|
| 讨论框架或解释指标 | 回答问题，不启动全套研究 |
| 专题分析 | 锁定一个可检验问题、数据分母、相反解释及可证伪指标 |
| 完整研究 | 先看[行业适配](references/sector-adapters.md)，用[十八项检查表](references/module-checklist.md)核对覆盖范围，按[深度手册](references/research-playbook.md)展开适用部分 |
| 更新 | 保留基线，列旧值或假设、新证据、变化机制、受影响结论及下个观察点 |
| 独立审核 | 从原始文件重建关键指标，复查最强反例，按重要性列错误、影响和修正方案 |

## 证据链与分析

1. 使用[研究任务表](templates/research-brief.md)固定产品边界、地区、渠道、客户、量额、税费、币种、价格环节和截止日期。区分中国市场、中国企业全球收入和全球行业规模。
2. 按[来源地图](references/source-map.md)收集资料。保留母表、原文位置、发布日期和修订信息。用[计算及证据规范](references/evidence-and-calculation.md)核对口径、单位、公式及舍入。
3. 先解释终端需求、供给与库存，再推导定价、成本传递和利润归属。核对出货与销售、名义产能与有效供给、短缺利润与持续经济回报。将资金占用、投入周期、替代和政策时滞纳入反证。避免用同一恒等式生成两个数字后声称独立互证。
4. 对每个核心判断列驱动变量、变动区间、观察期与失效条件。单列长期质量、当前位置和证据强弱。按[执行与复核](references/execution-and-review.md)处理分工、来源缺口和复核争议。

## 离线核查与交付

在本模块根目录下使用 Python 3.9+。仅新项目执行初始化。下例的 `PROJECT`、`INDUSTRY`、`REGION`、`AS_OF` 均由本次任务确定，日期为 YYYY-MM-DD。

```sh
python3 -B scripts/industry_check.py init --project "$PROJECT" --industry "$INDUSTRY" --region "$REGION" --as-of "$AS_OF" --mode full
python3 -B scripts/industry_check.py check --project "$PROJECT"
```

检查程序只核结构及已实现的计算约束，不能代替来源、因果和人工审核。对话直接回答。要完整报告时沿用指定大纲或[报告模板](templates/report-outline.md)，图表标注单位、来源和期间。交付前按[复核表](templates/review-checklist.md)逐项确认，适用内容不漏项，缺口注明影响。移动版表格过宽时拆表，不删数据。
