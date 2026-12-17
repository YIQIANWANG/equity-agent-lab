# A股（沪深）数据端点与验证路径

> 历史字段和接口可变。先用 `scripts/qt_quote.py` 核对实际响应的交易日、市场、币种与价格恒等式。缺失或不匹配时回原始响应与独立来源，不能套用旧索引。

场景：核实 A 股公司季报细节、公告列表、财报预约披露日期、股价K线、融资融券。
以下端点均为本环境实测可用（2026-08，伊利股份 600887）。

## 实时行情（A股，同港股一样走 qt.gtimg.cn）

```bash
curl -s --max-time 15 "https://qt.gtimg.cn/q=sh600887" | iconv -f GBK -t UTF-8
```

`~` 分隔字段（0-based；算术校验过：涨跌=[31]=现价−昨收、涨停/跌停=[47]/[48]=昨收×(1±板幅)、PE(TTM)=[39]×TTM净利≈总市值）：`[3]现价 [4]昨收 [5]今开 [30]行情时间戳 [31]涨跌 [32]涨跌% [33]最高 [34]最低 [36]成交量(手) [37]成交额(万) [38]换手率 [39]市盈率TTM [44]流通市值(亿) [45]总市值(亿) [46]市净率 [47]涨停价 [48]跌停价`。收盘后 16:00 起为当日收盘数据；引用前自检：总市值(45)≈现价(3)×总股本。

## 日K线（前复权）——首选腾讯，东财作备选

腾讯 ifzq（实测稳定，直接可用）：

```bash
curl -s --max-time 20 "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh600887,day,2026-06-01,2026-08-14,320,qfq"
```

返回 JSON：`data.sh600887.qfqday`（或 `day`）→ 每行 `[日期, 开, 收, 高, 低, 成交量]`。**行尾可能追加复权信息 dict**（实测宁德时代含除权行：`{'nd':'2022','fh_sh':'25.2','djr':'2023-04-25','cqr':'2023-04-26','FHcontent':'10派25.2元转8股'}`）——扫描「单日涨跌 >13% 且行尾带该字段」即定位除权/转增日（10 转 8 → 股本 ×1.8），据此建股本时间线算历史市值/PE（见[历史估值序列](historical-valuation-series.md)），也避免把除权重挫误读为暴跌；单次约 650 根，拉全史需分段。

东财 push2his（偶发返回空响应；重试/加 Referer/UA 无效时直接换腾讯）：

```bash
curl -s "https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=1.600887&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58&klt=101&fqt=1&beg=20260601&end=20260814"
```

secid 规则：沪市 `1.600887`，深市 `0.000xxx`。

## 公告列表（东财公告API，含日期+标题）

```bash
curl -s "https://np-anotice-stock.eastmoney.com/api/security/ann?sr=-1&page_size=100&page_index=1&ann_type=A&client_source=web&stock_list=600887"
```

返回 `data.list[].notice_date / title`。按 notice_date 字符串过滤可快速列出某区间全部公告（分红实施、发债兑付/发行、担保进展、质押、配售等），无需翻交易所 JS 页面。

## 巨潮资讯网官方公告检索（cninfo，A股公告权威一手源，2026-08 牧原实测）

证监会指定信息披露平台。用户要「增持/回购实施完毕的官网链接」「某公告原文」时，用这个拿官方 PDF 直链，比东财/新浪转载权威。两条 POST 端点：

**① 股票代码 → orgId**（每次换代码先查一次）：

```bash
curl -s 'http://www.cninfo.com.cn/new/information/topSearch/query' \
  -H 'Content-Type: application/x-www-form-urlencoded' -H 'User-Agent: Mozilla/5.0' \
  --data 'keyWord=002714&maxNum=10'
# 返回 [{"code":"002714","orgId":"9900022995",...}]
```

**② 按代码+日期区间拉公告列表**（seDate=起~止）：

```bash
curl -s 'http://www.cninfo.com.cn/new/hisAnnouncement/query' \
  -H 'Content-Type: application/x-www-form-urlencoded' -H 'User-Agent: Mozilla/5.0' \
  -H 'Referer: http://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search' \
  --data 'pageNum=1&pageSize=30&column=szse&tabName=fulltext&plate=sz&stock=002714%2C9900022995&seDate=2026-07-15~2026-07-25&isHLtitle=true'
```

返回 `announcements[]` 每项含 `announcementTitle`（标题）、`adjunctUrl`（PDF 相对路径）、`announcementId`、`announcementTime`（毫秒时间戳）。注意 stock 参数 = `代码,orgId` 用 `%2C` 连接。

**③ 拼出官方链接并验证**：
- PDF 原文：`https://static.cninfo.com.cn/` + adjunctUrl（如 `finalpage/2026-07-21/1225432023.PDF`）
- 网页详情页：`https://www.cninfo.com.cn/new/disclosure/detail?announcementId=<id>&orgId=<orgId>`
- 交付前 `curl -sI <pdf_url>` 确认 HTTP 200 + Content-Type: application/pdf，再发给用户

实测案例（牧原股份 002714，2026-07-20 发布「关于公司董事和高级管理人员加快实施增持股份计划暨实施结果公告」）：seDate=2026-07-15~2026-07-25 命中 3 条，标题带「实施结果」即可确认。用户只要链接时，附上核心数字摘要（增持股数/占总股本%/金额/截止日）可省一轮追问。

**④ 年报/中报正文检索不到时的降级：全文搜索接口**。hisAnnouncement 按日期区间检索可能只回子公司公告（30 条/页分页 + 标题差异），A+H 公司的年报正文常以「海外监管公告-XXXX年年度报告」标题挂出；用全文搜索一次命中：

```bash
curl -s 'http://www.cninfo.com.cn/new/fulltextSearch/full?searchkey=%E5%AE%81%E5%BE%B7%E6%97%B6%E4%BB%A3%202025%E5%B9%B4%E5%B9%B4%E5%BA%A6%E6%8A%A5%E5%91%8A&sdate=&edate=&isfulltext=false&sortName=nothing&sortType=desc&pageNum=1'
```

返回 `announcements[]`（含 `adjunctUrl`，PDF 直链拼法同前）。实测（宁德时代 300750）：命中「海外监管公告-2025年年度报告、2025年年度报告摘要」→ `finalpage/2026-03-09/1225002666.PDF`（240 页年报全文，含致股东信）；**年报挂网日与董事会决议日可能差一天（3-09 晚挂 / 3-10 决议），搜索窗口留 ±2 天**；orgId 不一定是纯数字（宁德时代 = GD165627），照用即可。

## 财报预约披露日期 / 公司大事 / 融资融券日更（东财F10，实测最可靠）

```bash
curl -s "https://emweb.securities.eastmoney.com/PC_HSF10/CompanyBigNews/PageAjax?code=SH600887"
```

返回 `dstx.data` 数组：`EVENT_TYPE='报表披露'` + `SPECIFIC_EVENTTYPE='中报预披露'` + `LEVEL1_CONTENT='于2026-08-27披露2026年中报'`；同一响应还含融资融券日更（融资余额、融资净买入额）与分红/解禁等大事。
**这是拿到预约披露日期的可靠端点**——datacenter-web 的 `RPT_PUBLIC_BS_APPOINTDATE` 已失效（"报表配置不存在"），上交所 periodic 页纯 JS 渲染且 query.sse.com.cn 探测无果，新浪预约页为空，都别浪费时间。

## 业绩报表（datacenter-web，columns 必须用 ALL）

```bash
curl -s "https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_LICO_FN_CPD&columns=ALL&filter=(SECURITY_CODE%3D%22600887%22)&sortColumns=NOTICE_DATE&sortTypes=-1&pageSize=8"
```

坑：columns 传具体字段名会报 "REPORT_DATE返回字段不存在"；必须 `columns=ALL`。此报表**没有** APPOINT_DATE 字段（预约日期走上面的 F10 端点）。

## 官方报表全文（PDF 提取不可用时的替代路径）

1. 公司官网投资者关系页常挂官方 PDF（如 yili.com/investors：季报/年报/业绩推介材料），curl 直接下载；**下载后先 `file`/看字节数验证是 PDF（CDN 拦截页仅约 300B）——被拦时带 `-A "Mozilla/5.0"` 重下即得正品**。
2. **新浪公告全文页是服务端渲染**，可直接抓正文表格（资产负债表/利润表完整数字）：
   `http://vip.stock.finance.sina.com.cn/corp/view/vCB_AllBulletinDetail.php?stockid=600887&id=<公告id>`
   id 从新浪公告列表页（vCB_AllBulletin）获取。实测与官方 PDF 数字逐项一致（如短借 59,050,990,165.43 元）。
3. 注意区分**合并报表与母公司报表**：同一页会先后出现两张资产负债表，母公司口径的短借/合同负债小得多（伊利2026Q1母公司短借 142.87 亿 vs 合并 590.51 亿），引用时务必确认是合并口径。

## 交叉验证纪律（本次实测要点）

- 媒体数字必须与官方报表核对；注意"营业收入"vs"营业总收入"口径差异（伊利2026Q1：347.41 亿 vs 348.25 亿，同比均为 +5.47%）。
- **一季报通常不披露分产品收入**（伊利只在年报/半年报披露）。分业务数字只能采信媒体发布会口径（第一财经等）并与券商研报交叉验证（伊利2026Q1：液奶 200.96 亿/+2.32%、奶粉及奶制品 93.53 亿/+6.13%、冷饮 43.97 亿/+7.1%；研报口径 201/93.5/44 亿基本一致，个别研报液奶增速 +4.4% 与公司口径 +2.32% 有差，标注来源差异即可）。
- 合同负债等科目：Q1 报告"期初"=上年末（2025-12-31），同比要用上年一季报的"期末"数。
