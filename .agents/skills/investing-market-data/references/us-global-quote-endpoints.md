# US / Global 行情与数据直连端点（2026-08-24 电力板块批量调研实测）

适用场景：web_search/web_extract（Tavily）返回 HTTP 432 或空结果时，以下直连源可零搜索拿到行情与财务数据。

## 1. 腾讯 US 行情（qt.gtimg.cn）
```
q=usNEE,usCEG,usVST,usD,usSO,usXLU   （纯代码，无交易所后缀；GBK 解码）
```
- 实测样本（2026-08-24 收盘）：NEE 84.10 / PE18.90 / EPS4.45 / mcap 1754.31 亿美元 / 股息率2.90%；CEG 273.43 / 26.73 / 10.23 / 968.78 / 0.61%；VST 135.66 / 22.88 / 5.93 / 455.32 / 0.67%；D 66.61 / 23.21 / 2.87 / 585.85 / 4.01%；SO 90.10 / 21.71 / 4.15 / 1036.48 / 3.33%
- 字段表：3=价，30=时间戳，38=换手率%（=成交量/总股本），39=PE(TTM)，41=静态PE(最近财年)，44=流通市值（亿美元），45=总市值（亿美元），46=公司英文名，47=EPS(TTM)，48/49=52周高/低，52=股息率%，62=总股本
- 校准：AAPL 41=41.60→FY25 EPS 7.46；JPM 41=17.80→FY25 EPS 20.02 → **idx41 是静态PE不是PB**（2026-08 之前误判为 PB 的教训）
- PE 自验公式：39 == 3/47，5 只全部精确成立；市值自验：45 ≈ 3×62/1e9

## 2. 腾讯 ADR（欧洲/日本公司）
usEONGY(E.ON) usRWEOY(RWE) usENGIY(Engie) usIBDRY(Iberdrola) usTKECY(TEPCO)
- 实测（2026-08-24）：E.ON 20.29/PE13.80/EPS1.47/股息2.42%；RWE 66.90/13.02/5.14/1.49%；Engie 29.41/15.84/1.86/4.17%；Iberdrola 93.68/20.85/4.49/2.55%；TEPCO 3.34/PE_TTM2.08/EPS1.61/静态PE-1.88（财年亏损）
- ADR 比例无关指标（PE/EPS/股息率）直接用；市值字段仅 1:1 可信——IBDRY(1562.77亿$)≈companiesmarketcap(156.39B)、EONGY/RWEOY/ENGIY 同理 ✓；TKECY 市值字段(53.53亿$) 与 cmc(5.21B) 差 10 倍 → 1:4 比例，不可用
- 静态PE 为负 → 最近财年亏损：可用来佐证媒体亏损报道的期间归属（东电 -1.88 → FY2025 亏损，与「950亿日元赤字」标题互证）

## 3. stockanalysis.com（美股财务/统计，服务端渲染，直接 curl）
- 概览 /stocks/{t}/：tag-strip 后按行 grep「Market Cap / Revenue (ttm) / Net Income (ttm) / Shares Out / PE Ratio / Forward PE / Dividend Yield」
- 季度利润表 /stocks/{t}/financials/?p=quarterly：`<tr>` 拆 `<td>`，首格为行名（Revenue / Gross Profit / Operating Income / Net Income / EPS (Diluted)），列序 Q2'26,Q1'26,Q4'25...；单位 $M；FY 合计=四季加总（本次 NEE FY25 营收 27,413M/净利 6,834M 等全部按此口径）
- 统计页 /stocks/{t}/statistics/：Book Value Per Share、EV/Sales、EV/EBITDA → **PB=价/BVPS**（NEE 84.10/27.39=3.07、CEG 3.04、VST 15.16、D 2.10、SO 2.62）
- ETF 页 /etf/xlu/：Expense Ratio、Shares Out、Dividend Yield、PE（XLU 实测：费率0.08%、514.25M份、股息2.77%、PE21.64；规模=份数×价≈222亿美元）

## 4. companiesmarketcap.com（欧/日市值）
- og:description 正则：`As of (?:January|February|...|August) 2026 (\w+) has a market cap of \$([\d.]+) Billion`
- 实测：Iberdrola 156.39B、E.ON 53.39B、RWE 52.83B、Engie 75.14B、TEPCO 5.21B（2026年8月）
- slug 注意：E.ON=`e-on`（`eon`/`eon-se` 404）、TEPCO=`tokyo-electric-power-company`（`tepco` 404）、Engie=`engie`、Iberdrola=`iberdrola`、RWE=`rwe`
- 当前 PE/PB 数值在 JS 图表中，静态 HTML 只有年度历史值（td floats）——查不到就标「未查到」，别硬抠
- 限流：连续 10-15 个请求后开始 ERR（HTTPError），加延时/降速重试

## 5. 东财 A 股业绩报表（datacenter-web.eastmoney.com）
```
/api/data/v1/get?reportName=RPT_LICO_FN_CPD&columns=ALL&filter=(SECURITY_CODE="600406")&pageSize=12&sortColumns=REPORTDATE&sortTypes=-1
```
- **排序字段必须 `REPORTDATE`（驼峰）**；`REPORT_DATE` → 报错「REPORT_DATE排序列不存在」；不加排序 → 行序按 UPDATE_DATE 混排，不同报告期相邻，必须排序+打印 REPORTDATE 与 NOTICE_DATE
- 字段：REPORTDATE、NOTICE_DATE（公告日）、TOTAL_OPERATE_INCOME、YSTZ（营收同比）、PARENT_NETPROFIT、SJLTZ（净利同比）、WEIGHTAVG_ROE（加权ROE）、BPS、EPSJB
- 披露状态判定：最新行 REPORTDATE=2026-03-31 即半年报未披露（8 月下旬披露季常见），别按「没搜到新闻」误判
- **TTM 验算（引用行情 PE 前必做）**：TTM归母净利 ≈ 市值/PE，与「FY25 − 去年同期 + 最新期」滚动推算比对——本次 7 只 A 股（国电南瑞/特变/许继/平高/思源/西电/三星）全部对上，误差 <0.05%

## 6. 新浪美股快照（hq.sinajs.cn）
```
list=gb_nee,gb_ceg,...   必须带 Referer: https://finance.sina.com.cn ，GBK 解码
```
- idx：0=名称，1=价，4=涨跌额，8/9=52周高/低，12=总市值$，18=总份额（ETF 用：VPU 83.6亿$、IDU 13.3亿$、XLU 222亿$ 口径）
- 时间戳为 EDT 盘前/盘后（如 "Aug 25 08:47AM EDT"），别当盘中价

## 7. ETF 基金档案（fundf10.eastmoney.com/jbgk_{code}.html，服务端渲染）
- 正则提取：基金全称 / 跟踪标的 / 业绩比较基准 / 成立日期、规模
- 实测：512580=广发中证环保产业ETF（中证环保产业指数）；159611=广发中证全指电力公用事业ETF；561560=华泰柏瑞同指数；562350=银华同指数（跟踪指数以 fundf10 为准，行情代码名如「环保ETF广发」可能只显示简称）

> 单位修正（2026-11-25）：上述腾讯美股快照市值按 1 亿美元解释，旧标记 `$B` 会误放大十倍。引用前用股价×股数验算；ADR另核份额比例。历史样本数值保留，不能当作当前行情。
