> 2026-11-25 使用说明：本文历史数字、参数及旧口径仅适用于其原锚定日；新研究优先遵守 [估值现行政策](valuation-policy.md)，不得继承统一美债、固定 ERP/g/税率或相互冲突的一次性调整规则。

> 当前输入新增：`company_type=non_financial`、`wacc.rf_currency/rf_source/erp_source/tax_source`、`tax_normalization_source`、`dcf.g_source`。标准 EPV 缺省 `g=0`；若提供 `epv.g != 0` 还需 `epv.g_source`。详细字段见共享政策；下面旧字段示例的数值不得直接作为本期默认。

# A 股三引擎事实包：从零取数与现金桥拆分

用途：`投资相关/个股/<公司>/研究底稿/` 还没有现成底稿时，从行情、东财三表、cninfo 年报把深度卡 `facts.json` 从零建起来。以下全部在东财／巨潮封装上实测（A 股深沪）；港股/美股走 `hk-market-baseline.md` 的间接法与币种口径。

## 0. 取数顺序（每步落盘，不重做）

1. 行情快照（价格／股本／市值，同一交易日）
2. 三表全量落盘（pickle），再按报告期取字段
3. 确认最新正式报告——**可能是上周才披露的季报**，别停在旧半年报
4. 年报 PDF → 附注（现金桥分项、D&A 补充资料、桥接科目、回购用途）
5. 分红／回购（接口取轮廓 ＋ 年报交叉定金额）
6. 组装 facts.json → `precheck.py` → `run_deep_card.py`

## 1. 行情（腾讯 qt.gtimg.cn）

```bash
curl -s "https://qt.gtimg.cn/q=sz002415" | iconv -f gbk -t utf-8
```

按 `~` 分割后的固定位（易错，别用名称猜）：

| 位 | 含义 |
|---|---|
| [1] [2] [3] | 名称／代码／现价 |
| [30] | 行情时间戳 |
| [39] | PE(TTM) |
| [44] | 流通市值（亿元） |
| [45] | **总市值（亿元）** |
| [46] | PB |
| 末尾两段 | 流通股本、**总股本（股）** |

三项核对：现价×总股本≈总市值（相对差 >0.01% 必须写进 `quote.source`）；总股本与最新报告期 `SHARE_CAPITAL` 是否一致（回购注销会变，差 <0.1% 可用报告期后变动解释）；行情币种＝报表币种。

## 2. 三表（东财封装）

```python
import akshare as ak
bs  = ak.stock_balance_sheet_by_report_em(symbol="SZ002415")   # 要带交易所前缀
is_ = ak.stock_profit_sheet_by_report_em(symbol="SZ002415")
cf  = ak.stock_cash_flow_sheet_by_report_em(symbol="SZ002415")
```

- 返回**全部报告期**（含刚披露的季报），`REPORT_DATE` 为 `YYYY-MM-DD`
- 先 `to_pickle` 落盘再反复取字段，避免反复重拉；单位是元，÷1e8 转亿元
- 利润表／现金流量表在季报期是**年初至今累计**：TTM ＝ 上年全年 − 上年同期累计 ＋ 本期累计

关键字段（东财英文名，拼错静默取空）：

- 资产负债表：`MONETARYFUNDS` `TRADE_FINASSET` `SHORT_LOAN` `NONCURRENT_LIAB_1YEAR` `LONG_LOAN` `BOND_PAYABLE` `LEASE_LIAB` `MINORITY_EQUITY` `TOTAL_PARENT_EQUITY` `TOTAL_ASSETS` `SHARE_CAPITAL` `CONTRACT_LIAB` `OTHER_CURRENT_ASSET` `NONCURRENT_ASSET_1YEAR`
- 利润表：`TOTAL_OPERATE_INCOME` `OPERATE_COST` `OPERATE_PROFIT`（EBIT 用它）`TOTAL_PROFIT` `INCOME_TAX` `PARENT_NETPROFIT` `FE_INTEREST_EXPENSE` `FE_INTEREST_INCOME` `OTHER_INCOME` `INVEST_INCOME` `INVEST_JOINT_INCOME`
- 现金流量表：`SALES_SERVICES` `RECEIVE_TAX_REFUND` `RECEIVE_OTHER_OPERATE` `BUY_SERVICES` `PAY_STAFF_CASH` `PAY_ALL_TAX` `PAY_OTHER_OPERATE` `NETCASH_OPERATE` `RECEIVE_INVEST_INCOME` `CONSTRUCT_LONG_ASSET` `ASSIGN_DIVIDEND_PORFIT` `FA_IR_DEPR` `USERIGHT_ASSET_AMORTIZE` `IA_AMORTIZE` `LPE_AMORTIZE`

## 3. 公告与年报原文（cninfo）

```python
ak.stock_zh_a_disclosure_report_cninfo(symbol="002415", market="沪深京",
    category="年报", start_date="20250101", end_date="20261018")
```

- 返回标题／时间／`announcementId`；PDF 直链 `http://static.cninfo.com.cn/finalpage/<公告日期>/<announcementId>.PDF`（curl 带 UA）
- `category` 用「年报」「半年报」「三季报」；**分红分类不可靠**，分红走 `stock_dividend_cninfo`
- 下载后 `pymupdf` 提全文另存 txt，再按关键词定位——260 页年报肉眼翻是浪费
- 必须回原文的项：其他流动资产／一年内到期非流动资产明细、收到/支付其他经营现金明细、D&A 补充资料、有息负债构成、回购用途、利润分配总额

## 4. 分红（按财年归属，不按派发日）

`ak.stock_dividend_cninfo(symbol="002415")` → 每行「分红类型（年度/中期）、派息比例（元/10股）、除权日、对应报告期」。同一财年可能两笔（中期＋年度），**相加**才是该财年股息。

金额优先级：
1. 年报「利润分配」章的「现金分红总额（含税）」——最权威
2. 年报披露的「本年及上年合计派发」减去已知的另一年
3. 每 10 股派息 ÷10 × 除权日股本（近似；回购专户会让它差 0.1–0.2%，只在无公告时用并标注）

## 5. 回购（先定用途，再分年归属）

`ak.stock_repurchase_em()` 给区间、已回购金额、完成日，但**不给用途**。用途必须回年报/公告：只有「依法注销减少注册资本」算注销型 O；用于股权激励/员工持股的不算。

O 按**现金支出财年**归属：取现金流量表附注「支付其他与筹资活动有关的现金—回购流通股份」的分年金额（实施年与注销年常相差一年，跨出窗口的写 0 并说明）。

## 6. `cash_years` 四栏拆分配方（11 步）

年报附注「收到其他与经营活动有关的现金」是标准四栏：政府补助／利息收入／收回受限货币资金／其他。拆法：

- `receipt_cash` ＝ 销售商品提供劳务收到的现金 ＋ 「其他」栏（**只有这一栏**进基数）
- `tax_refunds` ＝ 收到的税费返还（软件即征即退等，**经常性，不剔**）
- `investment_income` ＝ 取得投资收益收到的现金 ＋ 利息收入
- `nonrecurring_in_base` ＝ 0（补助已不在基数内）
- `cash_operating_expenses` ＝ 支付其他经营现金 − 存入受限货币资金
- 受限货币资金收付是中性项，两侧同时剔
- `delta_advances` ＝ 合同负债年末 − 年初（净增为正，引擎按「预收净增不加回」剔除）
- 对账：经营流入小计 ＝ 销售 ＋ 退税 ＋ 收到其他经营；拆完的差额必须恰等于被剔项之和（补助＋利息＋受限），差一分都要回头查漏

## 7. 桥接与 D&A

- 净现金 ＝ 货币资金 ＋ 交易性金融资产 − 有息负债；有息负债 ＝ 短期借款 ＋ 一年内到期的非流动负债 ＋ 长期借款 ＋ 应付债券 ＋ 租赁负债（非流动部分，别把一年内到期部分再加一次）
- `OTHER_CURRENT_ASSET`／`NONCURRENT_ASSET_1YEAR` 要回附注核：可能装着保本结构性存款（计入桥接），也可能全是待抵扣进项税与预缴税（不计入）
- D&A ＝ `FA_IR_DEPR` ＋ `USERIGHT_ASSET_AMORTIZE` ＋ `IA_AMORTIZE` ＋ `LPE_AMORTIZE`；**不含 `DEFER_INCOME_AMORTIZE`**（递延收益摊销是负债科目，不是资产折旧）
- 维护性 capex：优先证据＝「购建固定资产、无形资产和其他长期资产支付的现金」；当 capex/D&A > 1.5（扩张期）时两口径并列，主口径用实际 capex 并写明替代口径的每股差异

## 8. 异常项体检（出卡前必看）

- `INVEST_JOINT_INCOME` 突然放大（数倍于历史年度）→ 翻半年报「长期股权投资」表按被投资单位看，常见是产业基金的权益法估值变动，不是主营
- 处置子公司／债务重组／公允价值变动是否有年度跳变
- 存货、应收同比跳变 → 解释经营现金流与利润的背离（备货 vs 回款）
- 这些**不改三个引擎**（EPV 用历史窗口、DCF 用 FCFF、① 用完整财年），但 TTM PE/ROA 是报表口径，底稿与交付必须点名剔除后的读数

## 9. 收工前清单

- 现价×股本≈总市值、股本与报告期一致
- 净现金三项可加总回原值（gate 容差 0.2%）
- 五年利润表序列 + TTM 收入 + D&A + 维护性 capex 齐全
- 分红三年金额有公告出处、回购用途已核、O 按支出财年归属
- `cash_years` 每一行 `reconciled:true` 且差额可解释
- `precheck.py` 裁决写进底稿

## 10. 已有底稿的季度刷新（新一期季报披露后）

新季报一出，**先别重建 facts，按字段改**：共享字段与 `cash_years` 大多不动，动的是 TTM 与桥接。

| facts 字段 | 刷新方法 | 取处 |
|---|---|---|
| `anchor` / `quote` | 最新收盘价；市值＝价×股本 | 腾讯行情当日 |
| `bridge.*` | 现金／交易性金融／有息负债／少数股东全换最新期末 | 季报合并资产负债表 |
| `wacc.tax_effective` | 本期累计「所得税 ÷ 利润总额」 | 季报利润表 |
| `wacc.kd_pretax` | TTM 利息费用 ÷ 平均有息负债（期初期末均值） | 利息费用＝季报「财务费用」附注本期/上期两列滚 TTM（面板接口该字段常为空，见 §2 警告） |
| `wacc.we` / `wd` | 按新市值与新有息负债重算 | — |
| `dcf.fcff0` | 四项分别滚：OCF／利息费用／利息收入／capex | 季报 + 年报 |
| `epv.normalization.current_revenue` | TTM 收入同法滚动 | 季报 + 年报 |
| `epv.normalization.da` | **沿用上年年报 D&A**（季报不披露补充资料） | 年报现金流量表补充资料 |
| `basics` | PE＝市值÷TTM 归母；PB＝市值÷期末归母权益；ROA＝TTM 归母÷期末总资产 | — |
| `penetration.profit` / `payout` / `cash_years` | **不动**：① 走完整财年与年报现金重建，季报不进入 | 年报 |
| `penetration.rf.pct` | 中债 10Y 当日值，门槛 max(3.5%, Rf+2) | 中债／英为财情 |

刷新后必查两件事：

1. **最新单季 OCF ÷ 单季净利**——低于 0.3 时按 §8 体检营运资金，并在 `card_note` 备好替代口径（见[营运资金和合卡复核](reconciliation-examples.md)）。
2. **① 门槛价与上一张卡的差额是否只由 Rf 变化解释**（差额率 ≈ 门槛率变动 ÷ 原门槛率）；对不上说明现金基准被动过，回头查 `cash_years`。

同时重算并记下与上一张卡的差异表（价格／净现金／TTM 收入／FCFF／WACC／三档结果），交付时归因用——否则一张卡突然掉 ��30% 会被当成算错。
