# 价格序列、指数、基金与跨市场折算

接口和样本为历史记录，按本次交易日、市场、币种和复权口径重新核对。仅在有权限的范围内使用相应数据源。

## 港股日K/区间序列（腾讯 ifzq，2026-09 实测）
- **A股个股/指数日K（2026-10 实测）**：`https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sz300750,day,,,520,qfq` —— 行数组用 `data[code].get('qfqday') or data[code].get('day')` 兜底取；行格式 `[日期,开,收,高,低,量]`（收盘在第 3 列）；单次上限约 640 根。用途：β 回归（个股 vs 沪深300 日收益率 OLS）、区间高低、图表序列。
- 港股个股日K：`https://ifzq.gtimg.cn/appstock/app/hkfqkline/get?param=hk02097,day,,,40,qfq` → `data.<symbol>` 的 key 为 **`qfqday`**（无复权数据时可能回落为 `day`，代码用 `data.get('qfqday') or data.get('day')` 兜底）；行格式 `[日期, 开, 收, 高, 低, 量]`——**收盘在第 3 列**。恒指：`https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=hkHSI,day,,,30,qfq`（key 为 `day`）。
- 腾讯 hkfqkline 限制（2026-09 实测）：**param 必须带复权参数（`,qfq`），否则报 bad params**；单次最多 **640 根**，拉更长历史要按日期分段（`...,day,2020-09-01,2024-02-14,640,qfq`）。
- **港股超长历史 / 不复权「实际成交价」→ 东方财富日线（2026-09 实测，首选）**：`https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=116.09987&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58&klt=101&fqt=0&beg=20200901&end=20500101`（带 Chrome UA + `Referer: https://quote.eastmoney.com/`）——港股 secid 前缀 **116**；`fqt=0` 不复权 / `1` 前复权；上市至今 **全量一次给全**（实测 09987 给 1482 根）；klines 行 `日期,开,收,高,低,量,额,振幅`（**收盘第 3 个**）。
- 汇率与跨市拼接：USD/HKD 日度全历史直连 FRED CSV `https://fred.stlouisfed.org/graph/fredgraph.csv?id=DEXHKUS`（缺日按前值 ffill）；港美同权股的「港元市值」长序列 = 上市前用美股收盘×当日汇率×股本、上市后用港股价×股本拼接——拼接处若出现 3-5% 台阶，先查对应交易日美股实际涨跌（多为真实市场波动而非数据断裂）。
- **区间相对表现批处理（判断个股异动=个股 α 还是板块 β）**：对目标股+同行+指数循环拉日K，取「锚日收盘」（报告数据基准日）与最新一根收盘算区间涨跌幅再对比。实测（8/27→9/15）：蜜雪 -18.2% vs 恒指 -3.2%、古茗 -11.3%、茶百道 -9.1% → 个股显著跑输、α 为负。
- **港股分钟K线（60m/15m）＝雪球浏览器路线（2026-09 实测；腾讯 mkline 对港股 param error、东财港股分钟仅 ~3 天）**：browser 打开 `xueqiu.com/S/<代码>` 后页面内 fetch `https://stock.xueqiu.com/v5/stock/chart/kline.json?symbol=09987&period=60m&type=before&count=-640&indicator=kline&begin=' + Date.now()`（credentials:'include'；js() 会 await promise）；period 支持 60m/15m，实测各 ~500 根（60m≈3.8 月、15m≈1 月）；item＝[ts(ms),vol,open,high,low,close,…]。**begin 必须 Date.now() 动态取——写死时间戳会静默截断在该时刻**。⚠️ **末根「16:00」bar 混收市竞价极端价**（H/L 可偏离日线 ±5%，如低点 314 vs 日线 330）——下沿/破位判断用日线或常规时段口径，别用这根。

## 指数快照 / 美股指数日K / 外盘商品（2026-10 实测）
- **指数快照**（同一 qt 接口，逗号拼批）：`q=hkHSI,hkHSTECH,hkHSCEI,usDJI,usIXIC,usINX` 一次拉齐恒生 / 恒生科技 / 国企指数 / 道指 / 纳指 / 标普；A股指数＝`sh000001` 上证 / `sz399001` 深成指 / `sz399006` 创业板指。指数行的字段布局与个股快照不同——读「现价 / 昨收 / 时间戳 / 涨跌」前先打印原始行自检，勿套个股索引表。
- **美股指数近期日K**：`web.ifzq.gtimg.cn/appstock/app/usfqkline/get?param=usIXIC,day,,,8,qfq` → `data.<symbol>` 下 `day`，行 `[日期, 开, 收, 高, 低, 量]`（收盘第 3 列）。当前交易日的行是实时快照——盘中引用须看时间戳并注明「盘中/未收盘」。
- **美股指数日K 的备用路径（2026-10 实测）**：`usfqkline` 偶发返回空或报 `Can't load controller` 时，改 `https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param=us.DJI,day,,,10`——**代码带点号**（`us.DJI` / `us.INX` / `us.IXIC`），无点号的 `usDJI` 会报 `Can't load controller:UsKlineController`；行 `[日期,开,收,高,低,量]`，收盘第 3 列。
- **国内期货日K（新浪，2026-10 实测）**：`https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_MA0=/InnerFuturesNewService.getDailyKLine?symbol=MA0`（甲醇 `MA0`、LPG `PG0`、生猪 `LH0`/`LH2701` 同一模板；带 `Referer: https://finance.sina.com.cn`）——返回 JSONP 数组，元素 `{d,o,h,l,c,v,p,s}`，收盘取 `c`；同合约口径算周涨跌，别用主连（换月跳空）。
- **外盘商品 / 美元指数**（新浪，GBK + `Referer: https://finance.sina.com.cn`）：`hq.sinajs.cn/list=hf_OIL,hf_GC,hf_XAU,DINIW`——hf_OIL=布伦特原油连续、hf_GC=纽约金、hf_XAU=伦敦金现货、DINIW=美元指数。`hf_`/`DINIW` 的字段段位与股票不同（现价 / 高 / 低 / 昨结 / 开在前 10 段内），**用前先打印原始行核对段位**。
- 10Y 美债收益率：以财经报道口径核对（报道会标注时点；行情接口符号未验证）。

## 中证指数官网（csindex.com.cn）——指数全历史 / 成分权重 / 估值 / 编制（curl 直连，实测）
中证系指数（H30178、399989 等沪深代码均可）的权威全量数据，无需登录；带 UA + `Referer: https://www.csindex.com.cn/`：
- **全历史行情（自基日起全量）**：`https://www.csindex.com.cn/csindex-home/perf/index-perf?indexCode=H30178&startDate=20041231&endDate=20261010` → JSON 数组（tradeDate/open/high/low/close/change/changePct/tradingVol/tradingValue）。⚠️ 数据商（东财/腾讯）对部分指数只有残段历史（实测 399989 仅到 2015、H30178 仅到 2021）——**长期对比一律用官网全量**，勿拿残段下结论。
- **成分权重文件（每日）**：`https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/closeweight/<代码>closeweight.xls`（列：日期/指数代码/成分券代码/名称/交易所/权重%；真 .xls，用 `uv run --with pandas --with xlrd` 读）。
- **估值文件（近约 20 交易日）**：同前缀 `.../autofile/indicator/<代码>indicator.xls`——市盈率1=总股本口径、市盈率2=计算用股本口径，股息率同名双口径。
- **编制方案 / factsheet PDF**：`.../indices/detail/files/zh_CN/<代码>hbook.pdf`、`<代码>factsheet.pdf`（399 系编制方案文件名带时间戳前缀，用搜索结果里的完整 URL）。**factsheet 是双栏版式——pymupdf 默认提取乱序，必须按坐标（先 y 后 x）排序提取**，字段才对得上。
- 勿猜其他 API 路径（`csindex-home/indexInfo/*` 实测全 404）；指数数据就这 4 类来源。
- 指数对比研究配方（成分重合度/主题权重/回撤/归因/产品规模）见 `references/index-comparison-workflow.md`。

## 检索服务不可用时的直连数据源备用链（2026-08 实测；web_search/web_extract 返 HTTP 432 或空结果时用）
1. A股/美股/ADR 行情：qt.gtimg.cn（本 skill）
2. A股定期报告财务：`datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_LICO_FN_CPD`（filter=(SECURITY_CODE="600406")）——**sortColumns 必须写 `REPORTDATE`（驼峰），写 `REPORT_DATE` 报「排序列不存在」；不加排序行序按更新时间混排（相邻行可能跨报告期）**；须排序并打印 REPORTDATE+NOTICE_DATE(公告日) 双确认；字段含 TOTAL_OPERATE_INCOME/YSTZ/PARENT_NETPROFIT/SJLTZ/WEIGHTAVG_ROE/BPS。⚠️BASIC_EPS 跨期直接加总会被送转/增发坑（约1/4股票偏差>15%）——TTM EPS 用「归母净利加总 ÷ 最新总股本（市值÷现价）」，并与 现价÷快照PE 交叉验证。横截面比较另需统一样本、财年及数据可得时点
3. 美股行情/财务/统计：**stockanalysis.com 可直接 curl**（服务端渲染，Chrome UA 即可，无需登录）：/stocks/{t}/ 概览（市值/PE/Forward PE/股息率）、/financials/?p=quarterly 季度利润表（`<tr>/<td>` 正则解析，单位 $M，FY=四季加总）、/statistics/（每股净资产→PB）、/etf/{t}/（ETF 规模/费率）
4. 欧/日市值：companiesmarketcap.com/{slug}/marketcap/ 的 og:description 正则 `market cap of \$([\d.]+) Billion`（slug：iberdrola / e-on / rwe / engie / tokyo-electric-power-company；注意 E.ON 是 `e-on` 不是 `eon`；当前 PE/PB 在 JS 图表里、静态 HTML 拿不到；连续快速请求会被限流报 ERR）
5. ETF 跟踪标的/成立日：`fundf10.eastmoney.com/jbgk_{code}.html`（服务端渲染：基金全称/跟踪标的/业绩比较基准/成立日期）
6. 美股快照：hq.sinajs.cn list=gb_nee（必须带 Referer: https://finance.sina.com.cn，GBK 解码；idx12=市值$、idx18=份额）
7. 港股通资格 / 南向持股 / 港美双上市核查：上交所「港股通标的证券名单」Excel 直下 + 东财 RPT_MUTUAL_HOLD_DET 全量南向持股 + 腾讯快照 ADS 比例字段——配方见 `references/hk-stock-connect-checks.md`
8. 国内公募基金全史净值：`fund.eastmoney.com/pingzhongdata/{6位代码}.js`（https + 完整 UA/Referer；`Data_netWorthTrend` 的 y=单位净值、equityReturn=当日涨幅%——**收益/回撤一律用 equityReturn 累乘复权**，直接用 y 会因分红严重低估：实测同一基金 0.48%/年 vs 复权 4.20%/年）
9. 美股指数长历史（1999 年起）：东财 push2his `secid=100.SPX`（`klt=103` 月线 / `101` 日线；带 Referer quote.eastmoney.com）——标普 500 一次可拉 1999–2011 全量（2026-10 实测；同日 push2his 偶发 RemoteDisconnected，重试即通）。stooq.com 原 CSV 直连 2026-10 实测已被 JS 校验墙拦（返回验证页），勿依赖。

详细字段表与实测样本见 `references/us-global-quote-endpoints.md`。

## 名称/简称 → 代码解析（持仓截图核对，2026-09-11 实测）
- 腾讯 smartbox：`curl -sG "https://smartbox.gtimg.cn/s3/?v=2&t=all" --data-urlencode "q=红利100" | iconv -f GBK -t UTF-8`——股票/ETF/指数/场外基金一次解析（条目以 `^` 分隔，「H股消费」式非官方名查不到）。
- 场外基金：天天基金建议词 `https://fundsuggest.eastmoney.com/FundSearch/api/FundSearchAPI.ashx?m=1`，另传查询词参数 `key`（DWJZ=单位净值、FSRQ=净值日期）；实时估值 `https://fundgz.1234567.com.cn/js/<code>.js`。
- 匹配用「现价 + 当日涨跌幅」双对照（同简称可能是不同产品）；一次批量逗号拼 10+ 代码最省事。
- 持仓截图核对：各行市值求和应≈总市值、盈亏求和应≈总盈亏，先对账再解读。

## ETF / 上金所 专用字段（2026-09-24 实测；黄金/跨境 ETF 核溢价用）
- 沪市 ETF 快照（`qt.gtimg.cn/q=sh518880`，GBK）：**idx67/68 = 52周最高/最低**（与东财日K区间高低逐一对上；回撤口径「52周高 vs 现价」与行情 App 一致）；**idx77 = 溢价率%**（= 现价÷最新净值−1，实测 513100=+12.86%、518880=-0.17%、513030=+0.73%，均与净值复算一致——跨境 ETF 溢价坑一眼可查）；idx78 = 参考净值（IOPV 估计）、idx81 = 最新单位净值（与东财 f10 DWJZ 一致）；idx72/73/76 = 总份额。深市 ETF（159xxx）未逐项验证，引用前先打印原始行。
- ETF 净值核对：`http://api.fund.eastmoney.com/f10/lsjz?fundCode=513100&pageIndex=1&pageSize=3`，须带 `Referer: http://fundf10.eastmoney.com/jjjz_513100.html`（DWJZ=单位净值、FSRQ=净值日期）。
- 上金所金价：`https://hq.sinajs.cn/list=gds_AU9999`（沪金99，元/克）、`gds_AUTD`（黄金延期）；伦敦金 `hf_XAU`；汇率 `fx_susdcny`（均 GBK+新浪 Referer）。
- ⚠ `fundgz.1234567.com.cn/js/<code>.js` 对 ETF 代码实测 404（场外基金正常）——ETF 净值一律走上面 f10 接口。

## A/H 比价与汇率口径（含用户数字口径）
- 汇率（HKD→CNY）取腾讯外汇：`curl -s "https://qt.gtimg.cn/q=whHKDCNY" | iconv -f gbk -t utf-8`——返回 `v_whHKDCNY="310~港元人民币~HKDCNY~0.8543~..."`，**第 4 个 `~` 分隔字段 = 现价**。
- 算 A/H 价差：A（`shXXXXXX`）与 H（`hkXXXXX`）同一源一次拼接取价（`q=sh601390,hk00390`），把 H 按当日汇率折成人民币再比。
- **A/H 双上市的股数怎么取**：港股快照末尾两字段依次是「总股本、H 股股数」（00941 实测 216.96 亿 / 207.93 亿）；A 股股数 = 总股本 − H 股股数，亦可由 A 股快照 idx44 流通市值 ÷ 现价反推（880.92/97.58 = 9.03 亿股，两者吻合）。**混合市值 = A 股股数×A 价 + H 股股数×H 价（折报表币）**，绝不能用「总股本×A 价 + 总股本×H 价」——那是同一批股本按两种价各算一遍再相加，实测虚高 140%（35,677.81 亿 vs 真实约 1.47 万亿）。自检：混合市值必须落在 A 腿与 H 腿两个口径之间。
- **口径陷阱**：用户报「H 对 A 溢价 X%」时先按 **X = (A股 − H股×汇率) ÷ A股** 核算（即 H 相对 A 的折让）；标准 AH 溢价指数口径（A÷Hcny − 1）结果差很多（同一组价 36.8% vs 58%）——口径选错直接核错数字。对不上再换口径或直接问他。
- A/H 两地假期不同步（黄金周：A 休市、H 照开）：取价注明各自交易日，别拿不同日期的收盘硬算。
