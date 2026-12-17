# A 股公告检索与正文取数：可靠路径与坑

## 一、三条路径的分工

| 路径 | 端点 | 适用 |
|---|---|---|
| 东财公告列表 | `np-anotice-stock.eastmoney.com/api/security/ann?sr=-1&page_size=100&page_index=N&ann_type=A&stock_list=<code>` | 按时间浏览、发现新公告（含 `art_code` 供拼 PDF） |
| 巨潮区间检索 | `POST www.cninfo.com.cn/new/hisAnnouncement/query`，参数 `seDate=起~止&searchkey=<关键词>&column=sse&tabName=fulltext&plate=sh&stock=<code>,<orgId>` | **定位特定定期报告**（年报/季报/股东会资料），一次命中并直接给出 PDF 直链 |
| PDF 直链 | 东财 `https://pdf.dfcfw.com/pdf/H2_<art_code>_1.pdf`；巨潮 `https://static.cninfo.com.cn/<adjunctUrl>` | 要引用具体条款时的唯一可信来源 |

巨潮 orgId 用 `POST www.cninfo.com.cn/new/information/topSearch/query`（`keyWord=<6位代码>&maxNum=10`）查一次存下。

## 二、坑

1. **东财公告列表分页存在日期空档**：逐页翻时页与页之间可能整段跳过（页 1 覆盖最近数月、页 2 从更早的某天开始、页 3 又跳一段），**年报正好可能落在空档里，翻三页都找不到**。找定期报告不要靠翻页，改用巨潮按日期区间检索。
2. **`np-cnotice-stock` 的正文对长文档会截断——但同一接口靠 `page_index` 翻页能逐页拼出全文**：page_index=1 返回前约 4-5 千字，page_index=2,3,4… 依次返回后续分页（逐页顺序拼接，返回为空或量级骤降即到底），拼完再引用具体金额/期限/比例。拼接后仍缺目标段落（股东会资料类），再下 PDF 用 pymupdf 提取全文（需自备 pymupdf/pypdf）。**不要因为接口没给就得出「公司未披露」的结论。**
3. **东财 F10 `CompanyBigNews/PageAjax` 的 `dstx` 结构不稳定**：时而 `{..."data":[...]}` 形式、时而是裸 list，条目内部还可能出现嵌套 list。取值前做类型判断/递归遍历，不要按固定键路径取，否则报的是「'list' object has no attribute 'get'」这种与业务无关的错。
4. **F10 的 BPS 是「普通股口径」**：已剔除其他权益工具（永续债、优先股）。因此 `BPS × 总股本 ≠ 归母净资产` 是正常的，差额就是永续债规模（东航 0.4522 元 × 220.88 亿股 = 99.89 亿元，而归母净资产 354.04 亿元）。行情快照里的 PB 走同一口径，与「市值 ÷ 归母净资产」算出的数会差一倍以上——引用时写明用的是哪个口径。
5. **平台「同比增速」字段在基期为负时不可反推基期值**：其算法是 `(本期 − 基期) / |基期|`，符号信息已丢失（东航 2026Q1 归母 16.33 亿元、同比 +264.12%，反解得 +4.49 亿元，实际基期是 **-9.95 亿元**）。要上年同期单季数，回年报正文的「分季度主要财务数据」表取，或用「上年度年报累计 − 上年度三季报累计」逐季倒算。
6. **巨潮翻页会重复返回、0 条先怀疑参数**：`pageSize=50` 时同一公告会重复出现（实测 300 行仅 30 唯一），用 `pageSize=30` 并按 `adjunctUrl` 去重落盘；查询返回 0 条先做 control 对照（用已知有公告的公司跑同一代码路径）并用 topSearch 修正 orgId，勿先下「无公告」结论。
