# 美股上市（含美港双重上市）中国公司：数据路径速查

适用标的：YUMC、MNSO、TCOM、BABA、TME、PDD 等。配合[分市场取数](exchange-sources.md)使用。

## 1. 财报与公告：公司 IR 站 + SEC 双通道

**公司 IR 站（首选，新闻稿含全部财务表格）**

- 财报/公告 URL 模式：`https://<ir域名>/news-releases/news-release-details/<slug>`（Yum China = `ir.yumchina.com`）。
- **slug 不要凭记忆猜**：先抓列表页（如 `https://ir.yumchina.com/financial-news`），用浏览器提取真实链接：
  ```javascript
  [...document.querySelectorAll('a')]
    .filter(a => a.href.includes('/news-releases/news-release-details/'))
    .map(a => ({t: a.innerText.slice(0,60), u: a.href}))
  ```
  列表页一屏可见近一年全部财报/公告入口，同时得到交割公告、回购协议等非财报事件的准确 slug。
- 抓取工具：常规 HTTP 读取对 IR 新闻稿通常最稳；`web_extract` 亦可但偶发 timeout。约 10 万字符的大新闻稿会自动落盘（`cache/spillover/` 或 `cache/web/`，footer 给路径）——用 execute_code 定位关键词分段提取（highlights / outlook / 门店表 / 资产负债表 / 现金流），不要整页反复重抓。

**SEC EDGAR（交叉验证 + 原始报告）**

- 新闻稿的 SEC 镜像 = EX-99.1，URL 形如 `https://www.sec.gov/Archives/edgar/data/<CIK>/<accession>/<ticker>-ex99_1.htm`（Yum China CIK = 1673358）。
- 10-K / 10-Q / DEF 14A（代理声明，含高管薪酬 Summary Compensation Table 与董事持股）——管理层与治理调研的一手来源，比新闻可靠。

**电话会全文（中文转录，增量最大）**

- 雪球转录站：`https://stockmc.xueqiu.com/YYYYMM/<uuid>.html`——用浏览器 Bing 搜「<公司> 二季度 财报 电话会议 纪要」定位；正文含完整 Q&A（分析师机构名 + 管理层逐条回答），下一季度指引、新业务分项目标、融资细节常只在这里出现（比新闻稿和媒体摘要信息量大一个量级）。
- 无中文转录时再退英文字幕站（fool.com / insidermonkey 等）搜「<ticker> earnings call transcript」。
- 财报发布当周媒体解读（《财经》杂志、21 财经等深度稿）会补充电话会里没有的背景（客单价历史轨迹、竞品对照），可作二级源交叉。

## 2. 财务序列与同业估值

- `https://stockanalysis.com/stocks/<TICKER>/financials/`：5 年 + TTM 收入/利润/毛利率/FCF/股息/估值快照（含分部门收入表）。
- `https://stockanalysis.com/stocks/<TICKER>/financials/cash-flow-statement/`：**回购（Repurchase of Common Stock）与股息历史的最佳免费来源**——逐年金额直接给全（macrotrends 的 `/stock-buybacks` 路径已 404，别走）。
- `https://www.macrotrends.net/stocks/charts/<TICKER>/<slug>/revenue`：长序列收入 + 同业 PE 快照表（相对估值章用）。
- 口径注意：报表货币通常为 USD 而经营收入来自人民币——「剔汇率增速」与「报表增速」是两个口径，引用时标明；媒体标题常只取一个口径。

## 3. 双重上市（HK+US）行情、K 线与汇率

- 快照三件套（qt.gtimg，GBK 解码）：`hk09987`（港股行情，字段含 PE/市值/52 周区间）、`usYUMC`（美股快照）、`whUSDHKD` / `whHKDCNY`（实时汇率）。
- **历史 K 线用港股线路**：`https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=hk09987,day,<起>,<止>,1500,qfq`（返回 key 为 `qfqday`；Yum China 实测 747 根）。qt.gtimg 美股线路（`usYUMC.OQ`）同名接口可能只回 1 根——取数后先看条数再信。
- **PE Band 币种对齐**：港股价格（HKD）÷ 当日汇率 ÷ 美股 EPS（USD）＝ PE；报告标注汇率与日期。
- 交叉验证：港股价 × 总股本 ÷ 汇率 ≈ 美股口径市值，两边对得上再用（Yum China：331.60 × 3.4129 亿 ÷ 7.8422 = 144.3 亿美元 ✓）。

## 4. 股东回报与回购节奏

- 逐年回购/股息金额：stockanalysis 现金流表（见 §2）。
- **当年回购执行节奏（港股侧监测）**：`stock.finance.sina.com.cn/hkstock/news/<代码>.html`（GBK 解码）——新闻标题即含「于 X 月 X 日斥资 N 万港元回购 M 万股」，连续交易日密集出现 = 管理层在下跌中加速回购，是「市场反应」小节的硬素材。
- 股本验证：用 EPS 反推加权摊薄股本（净利 ÷ EPS）做年度序列自验；发行在外股本以行情接口给的最新值为准。
- 回购通常伴随注销公告（标题含「拟注销」），意味着每股指标的复利加速——与 EPS 增速放在一起解读。**「拟注销」≠ 已注销：注销核查口径（待注销池 vs 已注销、美股腿 T+1 vs 港股腿攒批）见 `hk-buyback-cancellation-research.md`。**

## 5. 财年与口径提醒

- 大部分中概为自然年财年，但个别公司历史上有过财年切换（如名创优品）——引用「年度/季度」前先确认当前财年截止日。
- 门店/业务数据优先用 IR 新闻稿内的原始表格（如 unit count by brand 的直营/加盟/新建/关闭全表），媒体转述常有子集口径差异。

## 6. ADS 比例：腾讯美股快照一步取（港美对价 / 「同权」核查用）

- `curl -s "https://qt.gtimg.cn/q=usBABA" | iconv -f GBK -t UTF-8` → 载荷里有一个 `1:x` 格式字段 = **「1 份 ADS = x 股普通股」**（实测：BABA 1:8、NTES 1:5、NIO 1:1、TCOM 1:1、OCFT 1:30、ZLAB 1:10、KC 1:15、ONC 1:13、BEKE 1:3、MNSO 1:4、WRD 1:3、HSAI 1:8）。
- 批量：逗号拼接，一次 ≤4 个代码较稳（实测 16 个会整批空响应）；代码格式 `usBABA`/`usJD`。
- **没有 `1:x` 字段 = 美股挂牌的是普通股本身**（当前基本只有百胜中国 YUMC）——「直接挂牌普通股 vs ADS 存托」的结构判据。
- 交叉校验：`比例 ≈ 美股价 × USDHKD ÷ 港股价`（差 1-5% 属 ADR 溢价/时段差；差约 2 倍即比例取错档）。
- 换算公式：港股理论价 = 美股价 × USDHKD ÷ 比例；美股理论价 = 港股价 × 比例 ÷ USDHKD。

## 7. 港股通资格核验（港美双上市标的是否可南向买入）

**A. 官方全量名单（首选，每日更新、约 690 条）**
```bash
curl -s "https://query.sse.com.cn/commonExcelDd.do?sqlId=COMMON_SSE_JYFW_HGT_XXPL_BDZQQD_L&keyword=" \
  -H "Referer: https://www.sse.com.cn/services/hkexsc/disclo/eligible/" -H "User-Agent: Mozilla/5.0" -o sse_hgt.xls
uv run --with pandas --with xlrd python3 -c "import pandas as pd; df=pd.read_excel('sse_hgt.xls'); print(list(df.columns), len(df))"
```
返回真 .xls（CDFV2，85KB 级）；列含「证券代码/英文简称/中文简称/品种」，5 位补零后匹配。页面入口：sse.com.cn → 服务 → 沪港通 → 港股通标的证券名单。

**B. 东财南向持股全表（反查 + 单只时间序列）**：`RPT_MUTUAL_HOLD_DET`，pageSize=500、约 660 只（每只两行 = A00003/A00004 两参与者）拉 3 页合并；带 `Referer: https://data.eastmoney.com/hsgtcg/`。单只时间序列同源（也用于「持续跑输是否南向撤退」归因，见[市场核对案例](cases-disclosures.md)）。

**C. 判定规则**：名称后缀 **-S = 第二上市 → 不满足港股通纳入条件**；-W = 同股不同权（不影响港美同权判断——两地交易的是同一类别股份）。「第二上市 → 转双重主要上市 → 纳入港股通」是固定链条（阿里 2024-08 转、9 月入通；百度 2026-09-07 一期入通）；跟踪「拟转主要上市」公告可预判下一个入通标的（蔚来 2026-06 已宣布计划）。名单每半年大调、季度小调（2026-09-07 一期 54 进 15 出）。**港股通持有的股份不能转换为美股**（中登名义持有）——「港美可互换」只对港美券商账户成立。

**D. 校验快照（2026-09-15 官方名单+两地对价逐家核验；名单调整后按 A/B 复验）**
在港股通（17 家）：百胜中国 9987/YUMC（普通股，无比例字段）｜哔哩哔哩 9626/BILI（1:1）｜中通快递 2057/ZTO（1:1）｜小马智行 2026/PONY（1:1）｜阿里巴巴 9988/BABA（1:8）｜百度 9888/BIDU（1:8）｜网易 9999/NTES（1:5）｜小鹏 9868/XPEV（1:2）｜理想 2015/LI（1:2）｜名创优品 9896/MNSO（1:4）｜贝壳 2423/BEKE（1:3）｜再鼎医药 9688/ZLAB（1:10）｜和黄医药 0013/HCM（1:5）｜百济神州 6160/ONC（1:13）｜金山云 3896/KC（1:15）｜禾赛 2525/HSAI（1:8）｜文远知行 0800/WRD（1:3）
不在（16 家；主因第二上市状态或指数筛选）：京东 9618、携程 9961、腾讯音乐 1698、微博 9898、知乎 2390、汽车之家 2518、蔚来 9866、华住 1179、新东方 9901、万国数据 9698、奇富 3660、陆控 6623、诺亚 6686、金融壹账通 6638、涂鸦 2391、宝尊 9991
