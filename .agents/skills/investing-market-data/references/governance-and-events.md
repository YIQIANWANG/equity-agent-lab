# 卖方预期、投资者结构与事件复盘

## 券商研报 / 机构持仓 / 股东 API（2026-08 验证）

东财还有一组免登录 API 直接补全"评级/目标价/盈利预测/北向持仓/基金持仓"：

- **研报列表+盈利预测**：`reportapi.eastmoney.com/report/list`，参数 `qType=0&code=002460`（**裸代码，不带 .SZ 后缀**，带后缀返回 0 条；`rcode=` 参数组合也返回 0 条）。**`beginTime`/`endTime` 必填**（缺任一即 400 "Required String parameter 'beginTime' is not present"），格式 `YYYY-MM-DD`。返回券商名、评级（emRatingName）、EPS 预测（predictThisYearEps/NextYear/NextTwoYear）、目标价（indvAimPriceT，**多数研报为空**）、发布日期。查"最新研报/评级"首选，比（可选装的）vibe-trading 的 get_research_reports 稳。港股研报库暂无数据。
- **研报全文 PDF（评级/盈测/目标价原文的最权威来源）**：list API 返回的 `infoCode`（形如 `AP202605111822140850`）拼直链 `https://pdf.dfcfw.com/pdf/H3_{infoCode}_1.pdf`，urllib + 浏览器 UA + `Referer: https://data.eastmoney.com/` 直接下载（web_extract 会误报 "private network" 拦截，走 urllib 即可）；装 pymupdf 后 fitz 取前 6 页文本，grep `评级|盈利预测|目标价|归母净利|EPS|对应PE` 行即得关键数据（例：信达 26/27/28E EPS 0.48/0.56/0.64、太平洋 26-28E 归母 3.36/4.02/4.67 亿、资源使用费征收比例原文）。注意 PDF 首页日期与 API publishDate 可能差几天（西南 2026-05-06 发布的年报点评，PDF 首页写 2026-04-23），归因时以 API 发布日+标题季度为准。**⚠️ 2026-08-31 顺丰实测：H3_AP 研报直链返回约 1KB 的 EO_Bot_Ssid 反爬 JS 页而非 PDF（换 H2 前缀/换 UA 均无效）——同日 H2_AN 公告直链（中报 8MB）可正常下载，反爬只针对研报直链。遇反爬不要反复重试：直接用 list API 已返回的 predictThisYearEps/NextYear/NextTwoYear/emRatingName 字段（评级+三年 EPS 预测足够写进研报），观点细节用慧博 hibor.com.cn/同花顺转载补；确需全文再走浏览器。**
- **行业/板块展望研报**：同一 API 换 `qType=1`（行业研报）+ beginTime/endTime，客户端按标题过滤"旅游/景区/社服/出行"等关键词，快速定位板块策略与双周报（例：国信 2026-08-20 社服投资策略、中银 2026-08-18 社服双周报），同样用 infoCode→PDF 全文提取观点。
- **十大股东（datacenter 版，带逐季变动列）**：`datacenter.eastmoney.com/securities/api/data/v1/get?reportName=RPT_F10_EH_HOLDERS&columns=ALL&filter=(SECUCODE="600054.SH")&sortColumns=END_DATE&sortTypes=-1&source=F10&client=PC` —— 一次返回多个季度的 END_DATE/HOLDER_NAME/HOLD_NUM/HOLD_NUM_CHANGE（直接标注"新进/不变/±股数"），比 PageAjax 的 sdgd 省事，适合机构持仓变动报告。
- **股东户数**：东财 `RPT_HOLDERNUMLATEST` 只返回 2015 年陈旧单行（实测），**别用它糊弄**。改走新浪 F10 `vCI_StockHolder`（见下节「治理与事件数据」）——有每季度户数全历史。
- **目标价补充路径（indvAimPriceT 为空时）**：①搜"机构评级 + 公司名"找**同花顺 iFinD 评级汇总文章**（`stock.10jqka.com.cn/<日期>/cXXXXXX.shtml`，如 2026-05-06/c676470384.shtml）——一篇给全近6个月各家评级/预测净利/目标价明细 + 最高/最低/均值统计；②慧博投研 `hibor.com.cn` 研报摘要页（搜"券商名-公司名-代码-标题"）有目标价原文；③注意统计窗口会漏掉更早的报告（例：广发 16.88 元目标价出自 2 月报告，不在 5 月"近6个月"汇总的 14.00-14.70 区间内，两处都要报告并注明日期）。
- **覆盖券商核查 + 最新研报日期**：新浪研报列表页 `stock.finance.sina.com.cn/stock/go.php/vReport_List/kind/search/index.phtml?symbol=sh600054&t1=all`（**GB18030 编码**，GBK iconv 会乱码；逐行正则 `<tr>...<td>序号</td><td class="tal f14"><a title="标题">...<td>日期</td><td>机构</td><td>研究员</td>`）——含东财 API 没有的券商（财通/长江/广发/国泰海通等），两表互补；可确认"某券商（中金/国元/华泰）是否覆盖过"及"中报点评是否已发布"。
- **北向持仓（季度）**：`datacenter-web.eastmoney.com/api/data/v1/get`，`reportName=RPT_MUTUAL_HOLDSTOCKNORTH_STA`，filter `(SECURITY_CODE="002460")`。字段：HOLD_SHARES（股数）、A_SHARES_RATIO（占A股%）、TOTAL_SHARES_RATIO（占总股本%）、FREE_SHARES_RATIO（占自由流通%）、HOLD_MARKET_CAP。只返回最新一期，与十大股东口径对比可算增减仓。
- **十大股东+基金持仓**：`emweb.securities.eastmoney.com/PC_HSF10/ShareholderResearch/PageAjax?code=SZ002460`（**注意是 SZ002460 带后缀**，与 reportapi 相反！）。`sdgd`=十大股东（END_DATE/HOLDER_NAME/HOLD_NUM/HOLD_NUM_RATIO/HOLD_NUM_CHANGE），`jjcg`=基金持仓明细（每行一只基金，字段是 TOTAL_SHARES/HOLD_VALUE/TOTALSHARES_RATIO，**没有** HOLD_NUM——需按 REPORT_DATE 聚合求和）。
- **AH 溢价**：无现成 API（RPT_AH_STOCK/RPT_AH_STOCK_PRICE 报表不存在）。用 qt.gtimg.cn 一次拉 A+H 行情（`q=sz002460,hk01772`，GBK 解码），按 `(A价 / (H价×汇率) - 1)` 计算；**汇率必须用实时值**：qt.gtimg.cn `q=whHKDCNY`（GBK 解码）或新浪 `hq.sinajs.cn/list=fx_shkdcny`（带 Referer），两源互验——勿用记忆汇率（2026-08 实测：误用 0.915 会把 A/H 溢价 21% 算成 13%，错 6.7pct 直接改写结论）；历史区间用文章报道数据点（如"2026-06-08约32%"）。
- **一致预期**：同花顺 `basic.10jqka.com.cn/<code>/worth.html` 给机构预测家数+2026净利（偶发反爬，失败就跳过）。

完整 URL 模板与字段见 `references/eastmoney-report-holdings-apis.md`。

## 治理与事件数据（新浪 F10 四件套，2026-08-22 石英股份实测）

东财覆盖不到的公司治理维度，新浪 F10 一页到底（**GBK 编码**，`decode("gbk","ignore")`）：

| 数据 | URL（前缀 `vip.stock.finance.sina.com.cn/corp/go.php/`） | 里面有什么 |
|---|---|---|
| **股东户数 + 前十大股东历史** | `vCI_StockHolder/stockid/<code>.phtml` | 顶部列全部季度锚点，正文按季度倒序。**每季度股东户数**（翻倍=筹码散户化）+ 前十大股东全部历史区间。页面 16 万+ 字符 |
| **历年分红配股** | `vISSUE_ShareBonus/stockid/<code>.phtml` | 公告日 / 方案 / 除权日 / 配股记录，官方口径 |
| **高管简历** | `vCI_CorpManagerInfo/stockid/<code>.phtml` | 董事长/高管履历、任职时间 |
| **违规记录** | `vGP_GetOutOfLine/stockid/<code>.phtml` | 警示函、监管处罚一览 |

**读法**：新浪页面用 `web_extract` 抓一次会落缓存，之后用 `read_file` 读缓存文件、按季度锚点行定位，**不要重复抓**。

## 股价异动复盘：板块对照法（必做）

复盘「某只股为什么突然暴跌/暴涨」时，**必须拉同行业 ETF + 指数一起算**，否则会把板块 β 当成个股 α：

```
日K：https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh<code>,day,<start>,<end>,320,qfq
同行：sh515790（光伏ETF）  sh512480（半导体ETF）  sh000001（上证）
```

**实测案例（2026-07 石英股份）**：个股 **-55%**，同期光伏 ETF -15%、半导体 ETF -25%、上证 -8% → **个股因素主导**，不是板块拖累。反过来若个股跌幅与 ETF 接近，就是 β 事件（板块杀），不必逐条找个股利空。

## 治理调研清单（六项）

| # | 查什么 | 关键点 |
|---|---|---|
| ① | 历史沿革 | 工商成立日期**以可转债上市公告书/工商页为准，别信百科**（石英股份实际 1999 年成立，百科写 1992） |
| ② | 股权结构 | 前十大 + **逐季股东户数** + 北向/社保/基金进出轨迹；**串季度看趋势**，别只看最新一期 |
| ③ | 管理层 | 简历、薪酬表（年报「董事和高管持股变动及薪酬情况」）、董事会换届、监管记录 |
| ④ | 事件复盘 | 日K + 最大回撤、跌停日成交额、大宗交易（金额/折价率）、两融、**板块对照**、传闻核查 |
| ⑤ | 分红回购 | 新浪分红全表、近三年累计分红比例、回购方案与实际执行 |
| ⑥ | 资本运作 | 首发/定增/配股/可转债（含已终止方案）/股权激励/**员工持股**（购买均价、存续期、展期） |

**输出纪律**：每条关键数据标来源 URL + 发布日期；查不到写「未查到」，绝不编造；传闻类（做空报告、财务质疑）明确标「未经证实」。
