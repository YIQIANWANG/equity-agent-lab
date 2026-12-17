# 财务字段、三表历史与跨市场费用口径

## 财务数据速取：东财 F10 主要财务 API（2026-08-25 对 12 家电力公司批量验证）

单接口拿全营收/净利/ROE/EPS/BPS 历史各期，免翻 PDF：

```
GET https://datacenter.eastmoney.com/securities/api/data/v1/get?reportName=RPT_F10_FINANCE_MAINFINADATA&columns=ALL&filter=(SECUCODE%3D%22<code.SH/SZ>%22)(REPORT_DATE%3D'2026-06-30')&pageNumber=1&pageSize=2&sortTypes=-1&sortColumns=REPORT_DATE&source=HSF10&client=PC
```

- **字段名与直觉不同**（勿用 TOTAL_OPERATE_INCOME / PARENT_NETPROFIT / ROE_WEIGHT——它们返回 None）：
  - 营收 `OPERATE_INCOME_PK`（另一行别名 `TOTALOPERATEREVE`）；营收同比 `OI_YOYRATIO_PK`
  - 归母净利 `PARENTNETPROFIT`；同比 `PARENTNETPROFITTZ`；扣非 `KCFJCXSYJLR`、同比 `KCFJCXSYJLRTZ`
  - 加权ROE `ROEJQ`；EPS `EPSJB`；BPS `BPS` — **BPS 是「普通股口径」**：已剔除永续债等其他权益工具，所以 `BPS × 总股本 ≠ 归母净资产` 是正常的，差额就是永续债规模（东航 0.4522 元 × 220.88 亿股 = 99.89 亿元，而归母净资产 354.04 亿元）；且**行情快照里的 PB 走同一口径**，与「市值 ÷ 归母净资产」算出的数能差一倍以上，引用时必须写明用的哪个口径
- **同比字段单位已是 %**（如 30.5 = +30.5%，长江电力 2026Q1 归母 +30.5%），不要再 ×100。
- **陷阱：pageSize>1 多期返回时，营收/净利/ROE 列全为 None**（只有 EPS/BPS 有值）——必须按 REPORT_DATE 单期过滤逐期查询（filter 用 `(SECUCODE="...")` + `(REPORT_DATE='2026-06-30')` 双条件）。8 月中报季判断披露状态：F10 出现 REPORT_DATE=2026-06-30 行即中报已出。
- 分红方案：`reportName=RPT_SHAREBONUS_DET`，filter (SECUCODE="...")，字段 `PRETAX_BONUS_RMB`（每10股派息税前元）+ `REPORT_DATE`（分红年度）+ `IMPL_PLAN_PROFILE`（方案文本，可识别年度/中期/特别分红）。股息率 = PRETAX_BONUS_RMB/10 ÷ 现价。
  - **按财年归集，别拿单次派息当年度分红**：多次分红的公司（中期＋年度＋特别，云南白药 2024 年起每年三笔）先按「归属哪个财年」把各次分派加总——归属看除权日，次年的年度分红仍属上一财年——再算派息率＝该财年合计派息÷该财年归母净利。取单笔会把 90% 的派息率算成 40%~50%，估值卡的 M 直接错一半。
- **港股（.HK secucode）此报表全空**（RPT_F10_FINANCE_MAINFINADATA / _HK / PC_HKF10 端点均无数据）→ 港股业绩改走东财公告 API：`np-anotice-stock` 的 `ann_type=H` + `np-cnotice-stock` 正文 API，可直接拿到 1816 中期业绩公告、1811 全年业绩公告的繁体全文（收入/溢利/每股派息/派息率），比抓 HKEX PDF 轻。
- 年报/半年报摘要正文可直接从 np-cnotice 拿（免 PDF）："2025年年度报告摘要" 含装机容量、发电量、分红等经营数据。**注意 3-4 月的年报摘要早于最新 50 条公告之外，需 page_size=100 翻 page_index=1..3；8 月的中报摘要则在第一页。**
- **分产品/分地区收入（主营构成）历史序列：F10 BusinessAnalysis 接口**（2026-08-31 顺丰验证）：`https://emweb.securities.eastmoney.com/PC_HSF10/BusinessAnalysis/PageAjax?code=SZ002352`（**code 带交易所后缀**，同 ShareholderResearch 约定）。返回 `zygcfx` 数组**一次含多个报告期**（实测 2024-12-31/2025-06-30/2025-12-31/2026-06-30 全返回）。字段：REPORT_DATE、ITEM_NAME（含「其中:时效快递」「速运及大件分部」等层级行）、MAIN_BUSINESS_INCOME（收入）、MBI_RATIO（占比）、MAIN_BUSINESS_COST（成本）、MAIN_BUSINESS_RPOFIT（毛利额）；**毛利率字段实测返回空，用 MAIN_BUSINESS_RPOFIT/MAIN_BUSINESS_INCOME 自算**。写研报「分部经济」章节要 2-3 年分部收入对比时优先用它——顺丰案例免下载 2025 年报 PDF 即拿到时效/经济/快运/冷运/同城/供应链及国际三年序列 + 分地区收入；年报 PDF 只在下钻到分部利润率/产能等细节时才需要下。

### 三张报表历史（算历史估值序列必用）

`MAINFINADATA` 只有 EPS/BPS 等摘要指标。要算 EV/EBITDA 这类派生指标的历史序列，用同一 datacenter 端点换 `reportName`：`RPT_F10_FINANCE_GBALANCE`（资产负债表）/ `RPT_F10_FINANCE_GINCOME`（利润表）/ `RPT_F10_FINANCE_GCASHFLOW`（现金流量表），`columns=ALL&pageSize=45` 一次返回 30-45 期。

**全量三表（含最近一期未审计季报、含所有科目）：新浪 vDOWN CSV 直下**，科目比东财全——`RPT_DMSK_FN_BALANCE` 只有十几个主要科目，取不到合同负债/在建工程/少数股东权益/归母权益：

```
https://money.finance.sina.com.cn/corp/go.php/vDOWN_BalanceSheet/displaytype/4/stockid/<6位代码>/ctrl/all.phtml
https://money.finance.sina.com.cn/corp/go.php/vDOWN_ProfitStatement/displaytype/4/stockid/<6位代码>/ctrl/all.phtml
https://money.finance.sina.com.cn/corp/go.php/vDOWN_CashFlow/displaytype/4/stockid/<6位代码>/ctrl/all.phtml
```

- **GBK 编码、tab 分隔**：第 0 行表头（`报表日期` + 各期 20260930/20260630/…），第 1 行是单位，第 2 行起为 `科目\t值\t值…`。季报发布当晚即可取到，比 PDF 快。
- **列错位坑（几乎必踩）**：表头首列是"报表日期"，但数据行从第二列开始，所以取值索引是 `dates.index(日期) - 1`。多减一位的后果是整张表错位到上一期，**症状是"最新一期资产负债表和中报一模一样"**——看到这个先怀疑索引，别怀疑数据源没更新。
- 科目名用中文原文（`归属于母公司所有者的净利润`、`经营活动产生的现金流量净额`、`购建固定资产、无形资产和其他长期资产所支付的现金`）；利润表的利润行**带序号前缀**（`三、营业利润`、`四、利润总额`、`五、净利润`），不带前缀会静默取到 None。
- 个别科目（固定资产、在建工程、合同负债）在新浪表里可能为空，用东财页面或财报 PDF 原文补，不要用 0 代替缺失。

- 现金流量表的**补充资料**字段给出折旧摊销明细：`FA_IR_DEPR`、`USERIGHT_ASSET_AMORTIZE`（**使用权资产折旧，租赁机队公司的大头，极易漏**）、`IA_AMORTIZE`、`LPE_AMORTIZE`、`DEFER_INCOME_AMORTIZE`；`FINANCE_EXPENSE` 是财务费用加回额。
- **补充资料只有半年报/年报有值，一季报/三季报为 0** → 派生序列一律走半年度频率 + TTM 滚动；每条带 `NOTICE_DATE`，做历史分位/回测时按公告日判断"当时已披露"。
- 股本用 `RPT_F10_EH_EQUITY`（`TOTAL_SHARES` / `H_FREE_SHARE`）。股本变动是**离散事件**，必须按每期实际股本算市值——用当前股本乘历史价会在增发年份错一大截。
- **算 EV/EBITDA 时利息必须加回**（EV 已含租赁负债，利润里再扣一遍就是重复计算），且折旧摊销不能只取"固定资产折旧"。

完整口径、行情/汇率源、建序列脚本与周期股读法见 `references/historical-valuation-series.md`。

### 费用结构 / 研发占比速取（利润表明细字段）

问"研发占成本/总支出多少""费用结构"类问题时，`RPT_F10_FINANCE_GINCOME` 单期即含全部所需科目：研发 `RESEARCH_EXPENSE`、销售 `SALE_EXPENSE`、管理 `MANAGE_EXPENSE`、财务 `FINANCE_EXPENSE`、营业成本 `OPERATE_COST`、营业总成本 `TOTAL_OPERATE_COST`。先自检"六项之和 = 营业总成本"（非金融企业），再算比例。

**口径规范（必做）**："占成本比例"有三种口径，必须全部给出并写明公式与数字（`11.53 ÷ 252.66 = 4.56%`），不要只给一种：①研发÷营业总成本（≈"总支出"，"占成本/占支出"的主口径）②研发÷营业成本（纯生产口径）③研发÷营收（行业通用，仅作参考列）。用户会逐项核对口径；"占成本"问题必须以成本口径作答，标注含糊或只给营收口径会被要求重算。口径定义、已验证基准数据与解读模板见 `references/rd-intensity-benchmarking.md`。

交叉验证第二源（利润表）：新浪 `money.finance.sina.com.cn/corp/go.php/vFD_ProfitStatement/stockid/<6位代码>/ctrl/<年份>/displaytype/4.phtml` —— 页面 GB18030；逐 `<tr>` 行正则解析；`ctrl/<年>` 页第一列是该年年报、其后年内各期倒序；取"营业总收入 / 营业总成本 / 研发费用"等行核对。与东财 F10 应完全一致；不一致先查列错位（表头日期 vs 数据列）。

### 美股研发 / 费用明细（SEC XBRL 直取）

要美股研发费用或利润表明细科目时，走 SEC XBRL（免 key）：`https://data.sec.gov/api/xbrl/companyconcept/CIK<10位CIK>/us-gaap/ResearchAndDevelopmentExpense.json`。**请求头必须带含联系方式的 User-Agent**，否则 403。

- 定位 CIK：accession 号前 10 位即 CIK（`0001408710-26-000028` → 1408710）；或拉 `https://data.sec.gov/submissions/CIK<cik>.json` 看 `filings.recent`。
- 下载 10-K 原文核对：submissions 的 `accessionNumber` + `primaryDocument` 拼 `https://www.sec.gov/Archives/edgar/data/<cik>/<accession去横线>/<primaryDocument>`，去标签后 grep 科目名——用于确认"某费用是否单列"（如 Fabrinet 无 R&D tag、研发并入 SG&A；"研发不单列"本身就是代工模式的信号）。
- companyconcept 返回 404 = 该 tag 不存在：改拉 `.../companyfacts/CIK<cik>.json`，过滤含关键词的 tag 再判断（文件大，先过滤后打印）。
- 美股无"营业总成本"科目：成本口径近似 = 研发 ÷（营收 − 营业利润），引用时注明含减值/重组、与 A 股口径有差异。
- 明细科目（研发/费用行）以 SEC XBRL 为准；行情工具的美股财报摘要只有头部行（营收/净利/营业利润/EPS），不含费用明细。
