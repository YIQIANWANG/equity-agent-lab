# 分市场查原件、股权与回购

先按任务范围定位现有报告和研究底稿，核对实际修改时间、来源版本及期间，再补缺。材料没有归档时回权威披露平台。以下命令和接口为历史用例，网页或接口响应不足时以当前官方原件为准。

行情优先用 `scripts/qt_quote.py`。`scripts/hk_quote.sh` 和 `tools/ashare_data.py` 按固定位置取数，只供初筛和排查，不能把它们与同源腾讯快照算成两个来源。

## 财报数据获取与时效确认

- 财报发布日：`web_search "<公司> <期间> 业绩 财报"` 找公告；注意港股 20:00 盘后发布，**当日新闻索引当晚即有**，但次日才全
- 财报期初（如 8/13 凌晨复盘 8/12 财报）：最新可核收盘价就是发布日收盘，不要臆造次日走势
- 美股 ADR 反应看美股时段；港股下一交易日数据在港股收盘（16:00 HKT）后才可查

## 港股行情：用 qt.gtimg.cn（中国大陆网络直连稳定）

```bash
curl -s --max-time 15 "https://qt.gtimg.cn/q=hk00700" | iconv -f GBK -t UTF-8
```

字段布局与回退链见 `references/hk-quotes-qtgtimg.md`；现成脚本：`scripts/hk_quote.sh 00700`。

## A股（沪深）数据端点

A 股公司（600887 等）的行情/日K/公告列表/预约披露日期/融资融券端点与验证纪律见 `references/a-share-data-endpoints.md`。要点速记：日K 用腾讯 ifzq（东财 push2his 偶发空响应）；**预约披露日期用东财 F10 `emweb.securities.eastmoney.com/PC_HSF10/CompanyBigNews/PageAjax?code=SH600887`**；公告列表用 `np-anotice-stock.eastmoney.com/api/security/ann`（返回 JSON 含 art_code）；**公告 PDF 直链 = `https://pdf.dfcfw.com/pdf/H2_<art_code>_1.pdf`**（2026-08 牧原中报实测：art_code=AN202608201828210235 → H2_AN202608201828210235_1.pdf 即 196 页全文，摘要/其他公告同法；`curl -sL -o` 下载后 `uv run --with pymupdf` 提取文本，4MB PDF 约 20 万字符，可全文检索分季度/生物资产/负债明细）；官方报表全文在 PDF 提取不可用时可抓新浪公告全文页（服务端渲染，vCB_AllBulletinDetail.php），并区分合并/母公司报表口径。**用户要「增持/回购实施完毕的官网链接」「官方公告原文」时，用巨潮资讯网 cninfo 两条 POST 端点（topSearch 拿 orgId → hisAnnouncement 按代码+日期区间检索）拿官方 PDF 直链，拼好链接先 `curl -sI` 验证 200 再交付**——完整 curl 配方与实测案例见该 reference「巨潮资讯网官方公告检索」小节。

## 港股公告/年报检索：HKEXnews 披露易 API

港股公司公告/年报 PDF 的权威全量来源（中国大陆直连稳定），两条端点即可按股票代码+日期区间检索：`prefix.do` 解析 stockId（10 位内部 ID，非股票代码）→ `titleSearchServlet.do` 拉公告列表（TITLE/FILE_LINK/DATE_TIME）。**注意返回的 `result` 是 JSON 编码字符串，外层 json.load 后还需 `json.loads(d['result'])` 才是数组**；`t1code=40000` 会过滤成单一文档类型（可当过滤技巧用）；`DATE_TIME` 为 `DD/MM/YYYY HH:MM`（如 11/09/2026 = 9 月 11 日，勿读成 11 月 9 日）。完整 curl 配方、字段说明、PDF 文本提取（uv+pymupdf）见 `references/hkexnews-search-api.md`。

## 港股公司治理/管理层/股权结构调研

任务涉及"管理层履历/持股、前十大股东、增减持记录、回购注销、员工人数、融资历程、股权激励、治理疑点"时，最快路径：同花顺 F10 港股页（`basic.10jqka.com.cn/176/HK<代码>/manager.html` 高管履历+任期+报酬，`holder.html` 主要股东多期快照+持股变动时间线）→ 年报/招股书 PDF 正则定位披露章节 → 联交所权益披露新闻交叉验证。完整工作流、章节定位表、姓名考证法与占比口径坑见 `references/hk-shareholding-governance-research.md`。

## 美股上市（含美港双重上市）中国公司

财报/公告走公司 IR + SEC 双通道：IR 发布 slug 别猜——先抓 `<ir域名>/financial-news` 列表页用浏览器提取 href；电话会中文全文在雪球转录站（stockmc.xueqiu.com，经 Bing 搜「公司名 电话会议 纪要」定位）；财务序列用 stockanalysis.com；双重上市标的历史 K 线用港股线路、PE Band 先折算汇率（HKD 价 ÷ USD EPS）。完整路径（IR slug 模式与落盘文件的提取法、SEC EX-99.1、回购节奏监测、汇率接口、ADS 比例与港股通资格核验）见 `references/us-listed-china-stock-research.md`。**查「港美同权/在不在港股通」类问题**（如「这种港美同权的还有什么」）：ADS 比例取腾讯美股快照 `1:x` 字段，港股通资格用上交所官方名单（Excel 直下）+ 东财南向持股双源核验——两步配方与在通名单快照见该 reference §6/§7。

## 港股回购注销核查（「XX 的回购都注销了吗 / 是不是回购完就注销」）

查一家港股公司回购是否注销、已注销/待注销各多少、有无转库存股：核心依据 = **翌日披露报表** Section I.A（已注销事件行）/ I.B（「待注销池」逐笔清单）/ II（「拟注销」 vs 「持作库存股」数目，注销式公司为 0）+ **月报表**（当月注销量、月底池余额）；用恒等式「待注销池 = 累计回购 − 已注销」交叉验证，对比 I.B 池跨期快照定位集中注销时点。检索路径（搜索取 hkexnews PDF 直链 → web_extract、etnet 逐日表、数据宝/格隆汇日报名单）、节奏基准（纯港股攒批 1-2 个月；港美双重上市 = 美股腿 T+1 注销 + 港股腿攒批）与旧年新闻甄别见 `references/hk-buyback-cancellation-research.md`。
