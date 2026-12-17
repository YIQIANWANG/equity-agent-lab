# 随包数据源与调用规范

> 历史字段和接口可变。先用 `scripts/qt_quote.py` 核对实际响应的交易日、市场、币种与价格恒等式。缺失或不匹配时回原始响应与独立来源，不能套用旧索引。

此文件复制原数据指引的主体，工具路径已落在本技能根目录。仅适配主文件已确认的口径边界，不引入另一套研究流程；财报以官方原件为事实基础，网页和结构化源作补充。表中“主/副”是原指引的检索顺序，不覆盖官方原件优先原则。

`tools/twstock_data.py`、`scripts/financial_rigor.py` 均已随包保留；实际使用状态以 `references/tool-status.md` 为准。源码许可证与内部出处保留在包内，但不写进公司报告。以下原示例仅示意格式，不是本轮公司数据。

# 财务数据获取与交叉验证规范

本规范保留原有取数清单，作为随包数据参考；下文来源表和历史阈值不是自动准出规则。实际财报以原始披露为准；第二来源用于核对录入和期间口径，转载不算独立原始证据，差异不能平均或仅因低于固定阈值就放行。工具当前限制见 `references/tool-status.md`。

---

## 数据源优先级

### 美股（PDD、腾讯ADR、网易ADR等）

| 优先级 | 来源 | URL | 获取方式 |
|--------|------|-----|---------|
| 1（主） | **macrotrends** | macrotrends.net/stocks/charts/{ticker} | 直接访问，无需注册 |
| 2（副） | **stockanalysis** | stockanalysis.com/stocks/{ticker}/financials | 直接访问，无需注册 |
| 原始一手 | SEC EDGAR | sec.gov/cgi-bin/browse-edgar | 10-K / 10-Q 原文 |

### 港股（腾讯0700、网易9999、美团3690等）

| 优先级 | 来源 | URL | 获取方式 |
|--------|------|-----|---------|
| 1（主） | **aastocks** | aastocks.com/tc/stocks/analysis/company-fundamental | 直接访问 |
| 2（副） | **macrotrends**（ADR代码） | 腾讯用TCEHY，网易用NTES | 直接访问 |
| 原始一手 | HKEX披露易 | hkexnews.hk | 年报PDF |

### A股（三七互娱、吉比特等）

| 优先级 | 来源 | URL | 获取方式 |
|--------|------|-----|---------|
| 1（主） | **东方财富** | eastmoney.com → 搜股票代码 → 财务报表 | 直接访问 |
| 2（副） | **巨潮资讯** | cninfo.com.cn | 原始年报/季报PDF |

### A 股三表与公告的程序化取数（实测端点）

三条路各有分工，别混用：**要原件走巨潮 API，要序列走新浪 CSV，要快照走东财 datacenter**。

**① 巨潮公告 API（拿 PDF 原件，权威）**

```bash
# 1) 代码 → orgId
curl -s "https://www.cninfo.com.cn/new/information/topSearch/query" \
  -H "Content-Type: application/x-www-form-urlencoded" --data "keyWord=300750&maxNum=10"
# → [{"code":"300750","orgId":"GD165627",...}]

# 2) 按日期窗拉公告（stock=代码,orgId；seDate=起~止）
curl -s -X POST "https://www.cninfo.com.cn/new/hisAnnouncement/query" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  --data "pageNum=1&pageSize=30&column=szse&tabName=fulltext&stock=300750%2CGD165627&seDate=2026-10-19~2026-10-21&isHLtitle=true"
# → announcements[].adjunctUrl = finalpage/2026-10-21/1225613175.PDF
```

PDF 直链＝ `https://static.cninfo.com.cn/` + `adjunctUrl`（curl 带 UA）。拿到 PDF 先 `pymupdf` 提全文存 txt 再按关键词定位，不要整页扫。

**② 新浪三表 CSV（一次拿全历史，适合做 4–8 期序列）**

```bash
for t in BalanceSheet ProfitStatement CashFlow; do
  curl -s "https://money.finance.sina.com.cn/corp/go/vDOWN_$t/displaytype/4/stockid/300750/ctrl/all.phtml" -o $t.csv
done
```

文件是 **GBK + 制表符分隔**；第 1 行是报告期列表（首格为「报表日期」），第 2 行单位（元）。科目名是中文（「归属于母公司所有者的净利润」「经营活动产生的现金流量净额」），比英文快照字段好读。

**⚠️ 列错位陷阱（必读）**：第 1 行首格是表头「报表日期」，而每行的数值从**第 2 列**起——所以 `i = dates.index("20260930")` 之后要取 `values[i - 1]`。直接取 `values[i]` 会把整张表错开一期，而且错得“看起来很合理”：中报的毛利率会被当成三季报、单季结论反向。**落盘后先用一个已知值对一次（如营收、归母），再往下算。**

**③ 东财 datacenter（结构化、快，但部分字段为空）**

`reportName=RPT_DMSK_FN_{BALANCE|INCOME|CASHFLOW}`，`filter=(SECURITY_CODE="300750")`，`sortColumns=REPORT_DATE`，单位元，返回最新一期在最前。

- **`FE_INTEREST_EXPENSE`／`FE_INTEREST_INCOME` 常返回 None**：利息费用与利息收入要回财报「财务费用」附注取（季报也披露本期/上期两列，足以滚出 TTM），不要因为面板给了字段名就假定有值。
- 主营构成与分部数据季报不披露，季报期不要去找；这属披露缺口，不是接口缺陷。

### 台股（台积电2330、联发科2454、大立光3008等）

| 优先级 | 来源 | URL | 获取方式 |
|--------|------|-----|---------|
| 1（主） | **FinMind API** | api.finmindtrade.com | `tools/twstock_data.py`（零依赖脚本，见下） |
| 2（副） | **Goodinfo台湾股市资讯网** | goodinfo.tw/tw/StockDetail.asp?STOCK_ID={代码} | 直接访问 |
| 原始一手 | 公开资讯观测站（MOPS） | mops.twse.com.tw | 财报原文/月营收公告 |

**FinMind 取数工具**（分析台股时优先调用，输出自带市值验算）：

```bash
python3 tools/twstock_data.py quote 2330        # 最新行情 + PER/PBR/殖利率 + 市值验算
python3 tools/twstock_data.py valuation 2330    # 估值指标 + PER一年区间 + 52周高低
python3 tools/twstock_data.py financials 2330   # 近5年年度核心财务（营收/毛利率/归母净利/EPS/ROE）
python3 tools/twstock_data.py revenue 2330      # 近13个月月营收及同比
python3 tools/twstock_data.py dividend 2330     # 近年股利政策（现金/股票股利、除息日）
python3 tools/twstock_data.py search 台積        # 搜索股票代码（注意台股名称为繁体）
```

台股特别注意：

1. **货币单位是新台币（TWD）**，与港币/人民币/美元混排时必须显式标注，跨市场对比先统一换算
2. **月营收是台股独有优势**：上市柜公司每月10日前强制披露上月营收，是跟踪基本面拐点最快的公开信号，财报精读或增量跟踪可按范围利用（`revenue` 子命令）
3. FinMind 损益表为**单季值**，工具已自动加总为年度值；不足4季的年份会标注"仅前N季累计"
4. FinMind 可匿名访问，有小时级限额。如要使用注册凭据，仅通过环境变量 FINMIND_TOKEN 提供，禁止将其写入仓库、日志或报告。
5. 交叉验证：FinMind 数值与 Goodinfo（或 macrotrends 上的 ADR，如 TSM）对照，误差规则同下；台积电等有 ADR 的公司注意 ADR 与台股原股的汇率/存托比率差异（1 TSM ADR = 5 股 2330）

---

## 执行规范

### 第一步：获取数据

对每个财务指标（收入、净利润、毛利率、经营现金流、资产负债率等），分别从**来源1**和**来源2**取数。

### 第二步：误差计算与标记

```
差异率（仅基期非零）= |来源1数值 - 来源2数值| / |来源1数值| × 100%；为零时报告绝对差异
```

| 误差 | 处理方式 |
|------|---------|
| ≤ 1% | 仅作差异提示；仍核对口径与原件，不自动判通过 |
| 1% ~ 5% | 标记差异，列两个值及已核实原因，不平均、不自动采用来源1 |
| > 5% | 回原始披露核对并说明差异；不能把阈值以内的冲突视为无问题 |

### 第三步：数据呈现格式

每个关键数据必须按以下格式标注：

```
收入：1,239亿元 ✅
  - macrotrends: 1,241亿元
  - stockanalysis: 1,237亿元
  - 误差: 0.3%
```

差异示例：
```
净利润：245亿元 ⚠️ 数据存在差异
  - macrotrends: 245亿元（GAAP）
  - stockanalysis: 278亿元（Non-GAAP）
  - 误差: 13.5% — 原因：会计口径不同（GAAP vs Non-GAAP）
```

---

## 常见差异原因（不一定是数据错误）

| 原因 | 说明 |
|------|------|
| GAAP vs Non-GAAP | 最常见，尤其是利润类数据 |
| 汇率换算 | 港币/人民币/美元换算时间点不同 |
| 财年定义 | 自然年 vs 财年（如苹果财年10月结束） |
| 合并口径 | 是否含少数股东权益 |
| 数据更新滞后 | 某平台尚未更新最新一期财报 |

---

## 特别规则

1. **未上市公司**（米哈游、莉莉丝等）：只有一手披露时注明单一来源与未交叉核验；只有实际估算才标 `[估计]`，不能把真实披露自动改成估计
2. **季度数据 vs 年度数据**：优先使用年度数据做交叉验证，季度数据部分来源可能有滞后
3. **原始财报优先**：若两个来源均与原始财报（10-K/年报PDF）不符，以原始财报为准，标记来源错误
4. **单季数据：正式披露值优先，同口径流量金额允许差分。** 先查目标正式报告及已披露年报「分季度主要会计数据」；已有对应单季值，不用差分替代。未直接披露时，收入、成本、利润、现金流等可加总的期间金额，只有在同币种、同单位、同主体/合并范围、同利润归属、同会计政策和修订基础、期间可衔接时才可差分，例如 Q2=H1−Q1、Q3=前三季度累计−H1、Q4=全年−前三季度累计、H2=全年−H1。全部由程序计算，保存算式、两个输入的原值/期间、来源文件/页码及事实编号，结果明确标注「推算」，不能冒充直接披露值；缺少可比条件就保留缺口。资产负债表时点余额直接取对应期末值；EPS、加权 ROE、毛利率等不得直接累计相减。单季毛利率先取得或同口径差分出单季收入和营业成本，再按（收入−营业成本）÷收入计算。历史差分与正式单季值不一致时先核对单位、营业收入/营业总收入、归母/合并净利、修订版本及舍入，不能把旧案例误差概括成“所有差分都不允许”。
5. **转载/镜像不算独立第二来源**：同一份公告的转载、数据平台转录只用于核对录入与期间口径一致性，不构成独立原始证据；两源冲突先查口径（单位 / 期间 / 合并范围 / 修订），解释差异，不取平均、不因差异小自动放行。

---

## 股价与复权（历史序列必读）

价格有三种口径，混用会让历史股价位置、长期涨幅、历史估值分位全部失真：

| 口径 | 含义 | 用途 |
|------|------|------|
| 不复权 | 实际成交价，除权除息日跳空 | 仅用于"当前时点"快照 |
| 前复权 | 以最新价为基准回调历史价 | 历史股价对比、N年涨幅、历史PE band 一律用它 |
| 后复权 | 以上市首日为基准前推 | 计算历史总回报/年化收益 |

规则：

1. 涉及历史价格的分析统一用**前复权**，且同一分析内**不得混用**复权与不复权来源。
2. 当前市值/当前PE 用**当前实际股价 × 当前总股本**即可，与复权无关——复权只影响历史序列。
3. 跨越拆股/大比例送转的每股指标（历史EPS、历史股价），必须复权还原后再同比。
4. 总回报/年化收益需计入分红（后复权已含），只看价格涨幅会低估。
5. 增发/回购后市值验算以最新总股本为准（`financial_rigor.py verify-market-cap` 偏差>5% 会提示核对）。

---

## 快速索引

| 场景 | 主要来源 | 备用来源 |
|------|---------|---------|
| PDD / 拼多多 | macrotrends.net/stocks/charts/PDD | stockanalysis.com/stocks/pdd |
| 腾讯 | macrotrends.net/stocks/charts/TCEHY | aastocks（0700.HK） |
| 网易 | macrotrends.net/stocks/charts/NTES | aastocks（9999.HK） |
| 三七互娱 | eastmoney.com（002555） | cninfo.com.cn |
| 吉比特 | eastmoney.com（603444） | cninfo.com.cn |
| Nintendo | macrotrends.net/stocks/charts/NTDOY | stockanalysis.com/stocks/ntdoy |
| Capcom | macrotrends（CCOEY） | stockanalysis（CCOEY） |
| 台积电 | tools/twstock_data.py（2330） | goodinfo.tw / macrotrends（TSM，注意1 ADR=5股） |
| 联发科 | tools/twstock_data.py（2454） | goodinfo.tw |
