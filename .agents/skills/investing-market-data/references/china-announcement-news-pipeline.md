# 巨潮公告查询 + 360 搜索 + PDF 提字管道（2026-08-24 黄山旅游采集验证）

本文件记录三块可直接复制的免费管道：巨潮公告 API、so.com 360 搜索抓取、PDF 文本提取，
以及政府网站反爬绕行方法。全部在"收集黄山旅游(600054.SH) 2026 经营动态"任务中逐条验证。

## 1. 巨潮资讯公告查询 API（cninfo hisAnnouncement/query）

POST `http://www.cninfo.com.cn/new/hisAnnouncement/query`（注意是 http，不是 https）

Form 参数（application/x-www-form-urlencoded）：

```
pageNum=1&pageSize=30&column=sse&tabName=fulltext&plate=
stock=600054,gssh0600054&searchkey=&secid=&category=&trade=
seDate=2026-01-01~2026-08-25&sortName=&sortType=&isHLtitle=true
```

- `stock` 格式：`<6位代码>,<orgId>`——**orgId 必须用 topSearch 查**（`POST http://www.cninfo.com.cn/new/information/topSearch/query`，`keyWord=<代码>&maxNum=10`）：沪市常形如 `600054,gssh0600054`，深市常为纯数字（如 `301308,9900048787`）；用 `gssz+代码` 之类前缀自行拼接会**静默返回 0 条**。
- `column`：沪市 `sse`，深市 `szse`。
- `seDate`：`YYYY-MM-DD~YYYY-MM-DD`（必填，否则返回空/错误）。
- `searchkey`：标题关键词过滤，可用（如 `中期`、`任职`、`回购`、`三季度`）。
- 翻页注意：`pageSize=50` 时翻页会重复返回（同一公告多次出现），用 `pageSize=30` 并按 `adjunctUrl` 去重。
- 必须带头：`Content-Type: application/x-www-form-urlencoded`、Referer `http://www.cninfo.com.cn/new/disclosure/stock?stockCode=600054`、浏览器 UA。

返回 JSON `announcements[]`，每项：
- `announcementTitle`（含 `<em>` 高亮需剥掉）
- `announcementTime`（**毫秒时间戳**，除以 1000 转日期）
- `adjunctUrl` = `finalpage/2026-08-25/1225498166.PDF` 相对路径 → 拼 `https://static.cninfo.com.cn/` 即可下载公告 PDF。

价值：一条请求拿全某股票某时段全部公告标题+日期+PDF 直链，可按关键词过滤，
比东财公告 API（np-anotice-stock）更直接，且 PDF 直链可直接喂给提取脚本。
用途示例：核实"中期分红授权是否股东会通过"（查股东会决议 PDF）、"是否实施中期分红"（半年报摘要 1.5 节"报告期不分配"）。

## 2. 360 搜索（so.com）抓取模板

```python
url = "https://www.so.com/s?q=" + urllib.parse.quote(q)  # 必须带浏览器 UA + Accept-Language
```
结果解析：条目在 `<li class="res-list">...</li>` 块内，`<h3><a href="...">标题</a></h3>`，
摘要与日期在块内纯文本（含"2026年7月5日 - ..."这类日期前缀）。

关键陷阱：
- 标题链接是 `https://www.so.com/link?m=...` 跳转 URL，**urllib/curl 直连返回 HTTP 400**（需浏览器 JS/cookie），不要追。
- 正确做法：用摘要文本（已含日期+关键数字）+ 条目末尾"反馈"旁标注的**源站域名**（如 `www.ahwang.cn反馈`、`k.sina.com.cn反馈`、`hsgwh.huangshan.gov.cn反馈`），直接去源站搜/猜文章路径（大皖新闻 m.ahwang.cn、新浪 k.sina.cn 的文章 URL 常可由 DDG 搜标题拿到）。
- 中文历史新闻（如"某景区暑期客流"）so.com 检索效果显著好于 DDG/Bing；DDG 更适合找官方公告镜像和最新事件。
- 本会话验证：so.com 命中"6月11日东大门开放"（大皖新闻）、"黄山-香港高铁 1月5日首发"（中安在线）、"日最大承载量调整为4万人"（新浪 2023-04-28）等，摘要足够成稿，再经 DDG 拿原文 URL。

## 3. PDF 文本提取（无 pdftotext 环境）

macOS 无 pdftotext；read_file 的 PDF 转换（anydoc）可能不可用 → 用 venv + pypdf：

```bash
# 使用本项目已有的 pypdf 环境，缺依赖时说明限制。
```

```python
from pypdf import PdfReader
txt = "\n".join((p.extract_text() or "") for p in PdfReader("banshu_full.pdf").pages)
open("out.txt", "w").write(txt)   # 中文正常；cninfo 生成的 PDF 文本层完整
```

提取后对关键章节用 grep 定位（如半年报里 `东海索道/托管/温泉/CBD/太平索道/高铁`，
年报里 `总工程师/副总裁/总会计师/聘任`）。

## 4. 政府/管委会网站反爬绕行

- 黄山风景区管委会官网（hsgwh.huangshan.gov.cn）及黄山市政府（huangshan.gov.cn）对 urllib/read_url 返 412/405（需要 JS 环境）。
- 绕行：官方公告几乎必被新闻站转载——大皖新闻（ahwang.cn）、合肥在线（hf365.com）、中新网安徽（ah.chinanews.com.cn）、光明网（gmw.cn）、澎湃政务号。DDG 搜"公告标题 关键词"即可命中转载全文（本会话用此法拿到管委会 2026-06-08 东大门开放公告全文与 8/9 暂停、8/11 恢复通告时间线）。
- 管委会"通知公告"列表页（hsgwh.huangshan.gov.cn/xwzx/tzgg/index.html）和"优惠政策"页（/lyfw/yhzc/index.html）的 DDG 摘要可当目录用（每条标题+日期），正文再走转载站。

## 5. 数据核对提醒（本次实战）

- 搜索"2026暑期客流"时大量混入 2024 年数据（115.47万/67.30万/48.17万 均为 2024 暑期）——以"同比2023/同比2019"基期措辞和发布日期识别年份，绝不直接引用。
- 口径冲突时以管委会/公司公告数字为准并注明双口径（例：2026五一 管委会 14.7万 vs 中新网"超15万"）。
- 每一条结论保留【来源URL|发布日期】；查不到写"未查到"。
