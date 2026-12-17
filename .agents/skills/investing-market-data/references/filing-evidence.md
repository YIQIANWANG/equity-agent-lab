# 公司公告、新闻与原件核实

按交付物择取入口。先找正式原文，再补充新闻和研报。检索失败、预约接口空值、正文被截断均不能单独证明未披露。

## 数据源优先级（权威性从高到低）

1. **公司定期报告 PDF（巨潮资讯 static.cninfo.com.cn）** — 产能表、资源权益表、产销量表、在建项目、未来计划的最权威来源。年报"经营情况讨论"章节包含：锂盐/电池设计产能分布表、全球资源权益比例表、产销量统计表（产量/销量/库存量）。
2. **公司公告 + 投资者关系活动记录表（东财公告 API）** — 业绩预告、投产公告、IR 记录表（管理层最新经营数据：项目产量、产能利用率、指引）。IR 记录比新闻更详细、更权威。
3. **东财新闻搜索 API + 文章全文** — 快速扫描媒体报道、券商观点；注意二手数据可能过时（如旧新闻中的持股比例 vs 年报最新比例）。
4. **券商研报全文** — china5e.com 镜像多家券商（中金、华泰等）研报全文，搜索引擎 site 搜索可定位；（可选）装了 vibe-trading 的话可用 `get_research_reports` 拿研报列表+盈利预测（该接口偶发 400，不是主路径）。

## 函数怎么选

`scripts/em_apis.py` 是标准库函数集合，无命令行接口。在入口目录中可用 `runpy.run_path("scripts/em_apis.py")` 取函数。直接运行文件不会为你采集材料。

| 要找的资料 | 入口 | 核对什么 |
|---|---|---|
| 媒体线索 | `em_search(keyword, page=1, size=15)`、`fetch_eastmoney_article(url)` | 标题及全文、日期、是否只转载同一来源 |
| 东财公告 | `get_announcements(stock_code, page=1)`、`get_ann_content(art_code)` | 列表分页可能漏项，正文函数仅取第一页 |
| 巨潮公告 | `cninfo_topsearch(keyword, max_num=10)`、`cninfo_announcements_paged(stock, se, searchkey="", column="sse", pagesize=30, max_pages=10)` | 明传代码与 orgId、交易所、起止日和分页上限，按公告 ID 去重。`cninfo_announcements` 的样本默认值不适用于当前目标 |
| 原件 | `download_cninfo_pdf(url, out_path)` | 提前建好工作目录，核实文件类型、页数、标题、期间、更正状态 |
| 预约披露 | `em_appointed_disclosure(security_code)` | 区分预约时间、实际发布时间和报告期，回交易所确认 |

以下为检索配方与历史接口现象，不能将示例公司或年份直接带入任务。

## 工作流

1. `em_search()` 多关键词并行搜新闻，收集候选文章 URL。
2. `fetch_eastmoney_article()` 抓关键文章全文（业绩预告解读、投产公告报道、资源项目进展）。
3. 找年报/半年报——**先试免 PDF 的轻路径**：①新浪公告全文页 `http://money.finance.sina.com.cn/corp/view/vCB_AllBulletinDetail.php?stockid=<6位代码>&id=<公告id>`（GB18030 解码，urllib+UA 直抓 800KB+ 全文无阻；id 用搜索"公司名 年报 新浪财经"或新浪公告页定位）——grep 任意章节（研发项目明细/员工构成/营业成本构成/核心竞争力）比下 PDF 快；②东财公告 PDF `https://pdf.dfcfw.com/pdf/H2_<art_code>_1.pdf` + pypdf（装法 `pip install --target <scratch>/pylibs -i https://pypi.tuna.tsinghua.edu.cn/simple pypdf`，再 `sys.path.insert(0, target)` 后 import——`--user` 装法在 execute_code kernel 里常 import 不到）。仍缺目标内容再走 PDF 全文：搜 `公司名 年报 site:static.cninfo.com.cn`，pymupdf/fitz 提取（macOS 无 pdftotext；新版 PyMuPDF 用 `import pymupdf`，`import fitz` 仅向后兼容）。
4. `get_announcements()` 拉公告列表 → 找"投资者关系活动记录表"（art_code 含 AN 开头）→ `get_ann_content()` 拿全文；**最近几次必通读**（同一披露季常有"分析师会议/现场参观版"与"网上业绩说明会版"两份，内容互补：前者业务与认证自述密集，后者问答与回避清单密集）——业绩说明会问答是唯一会认真解释"增收不增利/毛利为何比同行低/有没有进某客户链"的文件；管理层的回避回答（"以公告为准""暂不拆分披露"）本身也是信息，照实录。
5. 交叉验证：年报权益比例/产能 vs 新闻 vs IR 记录，以最新定期报告为准（例：Cauchari-Olaroz 旧闻说 51%，2025 年报口径为 46.67%）。

## 陷阱清单

- **东财公告详情页（data.eastmoney.com/notices/detail/...）是 JS 渲染**，curl 拿不到正文 — 必须走 `np-cnotice-stock` 内容 API。
- **东财公告列表分页存在日期空档**：逐页翻时页与页之间可能整段跳过（年报正好落在空档里，翻三页都找不到）。定位年报/季报/股东会资料改用 cninfo `hisAnnouncement/query` 的 `seDate` 区间检索，不要靠翻页。
- **`np-cnotice-stock` 的正文对长文档会截断，但同一接口靠 `page_index` 翻页能拼出全文**：page_index=1 只返回前约 4-5 千字，page_index=2,3,4… 依次返回后续分页（逐页顺序拼接，直到返回为空/量级骤降即到底）——长公告、年报摘要先这样拼全文再引用。拼接后仍缺目标段落，才下 `https://pdf.dfcfw.com/pdf/H2_<art_code>_1.pdf` 用 pymupdf 提全文。**不要因为接口没给就判断「公司未披露」**。
- **F10 `CompanyBigNews/PageAjax` 的 `dstx` 结构不稳定**：时而 `{..."data":[...]}`、时而裸 list，条目内部还可能有嵌套 list；先做类型判断/递归遍历再取值，否则报的是「'list' object has no attribute 'get'」这种与业务无关的错。
- **平台「同比增速」字段在基期为负时不可反推基期值**：算法是 `(本期 − 基期) / |基期|`，符号已丢失（东航 2026Q1 归母 16.33 亿元、同比 +264.12%，反解得 +4.49 亿元，实际基期是 **-9.95 亿元**）。要上年同期单季数，回年报正文的「分季度主要财务数据」表取（半年报没有该表）。
- 东财文章正文在 `var articlecontent = "..."` JS 变量里，需 `unicode_escape` 解码（正文中的中文是转义后的 \uXXXX）；直接 strip HTML 会拿到大量页脚噪音。**caifuhao（财富号）等页面不一定有这个变量**——取不到就退回对 raw HTML 直接 `re.finditer("关键词")` 取上下文：互动易问答的答复原文常完整嵌在页面 JSON 串里，按关键词（公司名/数字/「回复」）就能定位提取。
- **cninfo `hisAnnouncement/query` 直查可用**：POST `http://www.cninfo.com.cn/new/hisAnnouncement/query`，form 参数 `stock=<6位代码>,<orgId>`——**第二段是巨潮 orgId，必须用 topSearch 查，不要自行拼前缀**：沪市形如 `600054,gssh0600054`，深市常为纯数字（如 `301308,9900048787`）；orgId 查询接口 `POST http://www.cninfo.com.cn/new/information/topSearch/query`（`keyWord=301308&maxNum=10` → 返回 code/orgId/zwjc）。拼接错误（如 `gssz+代码`）会**静默返回 0 条**。`column=sse`（沪市；深市 `szse`）、`seDate=2026-01-01~2026-08-25`、`tabName=fulltext&pageNum=1&pageSize=30&isHLtitle=true`，头带 `Content-Type: application/x-www-form-urlencoded` 与 Referer `http://www.cninfo.com.cn/new/disclosure/stock?stockCode=301308`。返回 `announcements[]`：announcementTitle / announcementTime（毫秒时间戳）/ **adjunctUrl=finalpage/YYYY-MM-DD/<id>.PDF 直链**；`searchkey` 支持关键词过滤（如"中期"）。一次拿全公告列表+PDF 直链，比东财公告 API 更直接；`scripts/em_apis.py` 已封装 `cninfo_topsearch()` / `cninfo_announcements*()`。失败再退搜索引擎 site:static.cninfo.com.cn。
- **巨潮翻页会重复返回、0 条先怀疑参数**：`pageSize=50` 翻页时同一公告会重复出现（实测 300 行仅 30 唯一，同一公告最多重复 7 次）——用 `pageSize=30` 并按 `adjunctUrl` 去重落盘。查询返回 0 条时，先拿已知有公告的公司/区间做 control 对照、再用 topSearch 修正 orgId，不要先得出"公司没有公告"。
- 新浪财经公告列表页（vCB_AllBulletin）结构抓取不稳定（GBK + 反爬），跳过。
- **定期报告披露状态/预约日（判定"报告发没发"必查）**：`https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_PUBLIC_BS_APPOIN&columns=ALL&filter=(SECURITY_CODE="301308")&pageSize=20&sortColumns=REPORT_DATE&sortTypes=-1` → 字段 REPORT_TYPE / REPORT_YEAR / REPORT_DATE / FIRST_APPOINT_DATE / APPOINT_PUBLISH_DATE / ACTUAL_PUBLISH_DATE；**ACTUAL_PUBLISH_DATE 为空不能判定尚未发布**，再以 cninfo 公告列表确认实际标题与文件类型（正式报告 / 业绩预告 / 业绩快报）。媒体报道（如财富号）可能谎报已披露。港股董事会会议通知（8月中旬）通常比 A 股披露早 1-2 周，可用作"报告即将披露"信号。
- 搜索 API 的 jsonp 返回形如 `cb({...})`，用正则剥掉 `cb(` 前缀再 json.loads。
- **东财新闻搜索关键词：多词（含空格）会被静默忽略，返回一批泛新闻**——与 sort 参数无关（实测 `sort=time` + 单关键词"黄山旅游"正常返回 8/24 半年报快讯；`keyword="景区板块 下半年"` 则返回无关新闻）。策略：**单关键词 + 客户端按标题二次过滤**；多词需求拆成多次单关键词查询。`reportapi` 的 `search=` 参数同理是摆设（`code=*&search=黄山旅游` 返回最新 100 条无关研报），过滤只能靠 `code=`。
- **reportapi code 不带交易所后缀**（`code=002460`）；而 F10 PageAjax 的 code **带后缀**（`SZ002460`）——两个接口约定相反，别混用。
- **reportapi 必带 beginTime/endTime**，缺任一直接 400；`/report/detail?infoCode=` 接口 404 不可用，摘要走 `data.eastmoney.com/report/info/<infoCode>.html`，EPS/PE 字段在 list 响应里直接有。
- **新浪 vReport_List 页是 GB18030 而非 GBK**（iconv -f GBK 输出乱码）；页内搜索表单的 `pubdate` input 默认填当天日期，grep 日期时是假阳性，只认 `<tr>` 行内的 `<td>` 日期。
- **定期报告 PDF 镜像**：雪球直链模式 `stockmc.xueqiu.com/YYYYMM/<code>_YYYYMMDD_xxx.pdf`（如 600054_20260825_5MRP.pdf），fitz 提取十大股东增减（报告期内增减列）、资源使用费、分业务毛利率比东财 JS 渲染的公告页省事；东财 notices 摘要页仍是 JS 渲染。
- **A股旧闻防混指纹**：搜索"目标价/暑期/客流"时旧闻大量混入（例：搜狐/头条 2024 年"暑期超热"文被搜出，用"同比2023年"等基期措辞识别为旧闻）；目标价必须核对发布日与预测年份，同花顺聚合文的统计窗口也可能漏掉更早报告。
- datacenter-web 的 reportName 必须是真实存在的报表（RPT_AH_STOCK / RPT_AH_STOCK_PRICE 不存在 → 报"报表配置不存在"9501）；先小 size 试探。
- 检索工具无结果时，换用公开披露平台、公司投资者关系页面或交易所静态 PDF。同一正文连续失败时保留缺口。
- **融资融券：两个官方接口都不可靠，直接用新闻快照**：东财 `RPTA_RZRQ_LSHJ` 会返回 `success:false`；腾讯 rzrq 接口已废弃（`Call to undefined method`）。**别死磕 API**，从雪球快讯/新浪个股资讯/东财新闻页里捞「X月X日获融资买入 xx 万元，融资余额 xx 亿元，占流通市值 x%」这类句子，足以描述杠杆盘趋势。
- **员工持股计划：「存续期即将届满提示公告」通常提前约 6 个月发布**，别把它误读成马上到期。实测（石英股份第四期）：展期至 2027-02-15，2026-08-13 就发了提示公告，与 2024-08-10 那次提前 6 个月提示的模式一致。查展期要回看上一轮公告的到期日，不能只看提示日。
- **公司官网常见 WAF 拦截**（urllib/curl 直抓返回 403）：改走 opencli browser（Chrome Bridge）——`opencli browser <会话> open "<url>" --window background`，再 `opencli browser <会话> eval 'document.body.innerText'` 取正文。官网新闻页是"核心部件 100% 自研自制""通过 XX 认证"这类**公司口径声明的一手来源**，回答自制/认证类问题优先抓官网。
- **akshare 三表封装的「交易性金融资产」常为空，不得直接拿去算净现金**：`ak.stock_balance_sheet_by_report_em` 的 `TRADE_FINASSET` / `FVTPL_FINASSET` 即使公司持有大额理财也会返回空值（理财列在附注「交易性金融资产」下），照字段算净现金会少算几十亿（云南白药 2026H1 附注 47.51 亿元、字段全空）。做净现金/EV/估值前，凡该字段为空但公司历史上有理财或结构性存款，必须下中报/年报 PDF 核附注。同一封装里 `SHARE_CAPITAL` 还可能是报告期旧值（与行情总股本差零头），市值一律用行情总股本×价格并对账 `price×shares`。
- 所有请求带浏览器 UA + Referer（如 `https://so.eastmoney.com/`），否则易被拒。
- 子代理汇报时：每条数据标注来源+日期；查不到的明确写"未查到"，绝不编造。**"龙头/唯一/Tier1/份额六成"类说法只认公告/年报/IR/互动易原文——雪球、短视频、财富号只能当线索，公告查不实就标"未证实（帖口径）"；用户对官方口径与媒体口径的区分有硬要求。**
