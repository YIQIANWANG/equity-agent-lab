"""东方财富 + 巨潮 A股/港股公司数据收集核心函数。

用法：复制本文件函数到你的脚本，或 `from em_apis import *`。
所有请求带浏览器 UA + Referer，避免被拒。

巨潮检索注意：stock 参数为 `<6位代码>,<orgId>`，orgId 必须用 cninfo_topsearch() 查
（勿用 "gssz"+代码 之类前缀自行拼接，会静默返回 0 条）；区间翻页用
cninfo_announcements_paged()（pageSize=30 + 按 adjunctUrl 去重）。
"""
import html
import json
import re
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


def em_search(keyword, page=1, size=15):
    """东方财富站内新闻/文章搜索（免登录）。返回 [{date,title,url,snippet}]。
    关键词用中文短语命中率最高；多关键词并行调用。"""
    param = {
        "uid": "", "keyword": keyword, "type": ["cmsArticleWebOld"],
        "client": "web", "clientType": "web", "clientVersion": "curr",
        "param": {"cmsArticleWebOld": {"searchScope": "default", "sort": "default",
                  "pageIndex": page, "pageSize": size, "preTag": "<em>", "postTag": "</em>"}},
    }
    url = ("https://search-api-web.eastmoney.com/search/jsonp?cb=cb&param="
           + urllib.parse.quote(json.dumps(param, ensure_ascii=False)))
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Referer": "https://so.eastmoney.com/"})
    raw = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
    m = re.search(r"cb\((.*)\)\s*$", raw, re.DOTALL)          # jsonp 返回形如 cb({...})
    data = json.loads(m.group(1)) if m else json.loads(raw)
    out = []
    for a in data.get("result", {}).get("cmsArticleWebOld", []):
        t = html.unescape(re.sub(r"</?em>", "", a.get("title", "")))
        d = html.unescape(re.sub(r"</?em>", "", a.get("content", "")))[:300]
        out.append({"date": a.get("date", ""), "title": t,
                    "url": a.get("url", ""), "snippet": d})
    return out


def fetch_eastmoney_article(url):
    """东财文章正文：正文在 var articlecontent="..." JS 变量中，中文为 \\uXXXX 转义。
    必须 unicode_escape 解码；直接 strip HTML 只会拿到导航/页脚噪音。"""
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Referer": "https://so.eastmoney.com/"})
    raw = urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "ignore")
    m = re.search(r'var articlecontent\s*=\s*"(.*?)";?\s*</script>', raw, re.DOTALL)
    if not m:
        m = re.search(r'var articlecontent\s*=\s*"(.*?)"', raw, re.DOTALL)
    if m:
        content = m.group(1).encode("utf-8").decode("unicode_escape", "ignore")
        content = re.sub(r"<[^>]+>", "", content)
        return html.unescape(re.sub(r"\s+", " ", content)).strip()
    return ""   # 非东财文章页或结构变化


def get_announcements(stock_code, page=1):
    """东财公告列表。返回 [{notice_date,title,art_code}]。
    art_code（AN 开头）是后续取正文的钥匙。"""
    url = ("https://np-anotice-stock.eastmoney.com/api/security/ann"
           f"?sr=-1&page_size=50&page_index={page}&ann_type=A&client_source=web"
           f"&stock_list={stock_code}&f_node=0&s_node=0")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    raw = urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "ignore")
    data = json.loads(raw)
    out = []
    for a in data.get("data", {}).get("list", []):
        out.append({"notice_date": a.get("notice_date", "")[:10],
                    "title": html.unescape(a.get("title", "")),
                    "art_code": a.get("art_code")})
    return out


def get_ann_content(art_code):
    """东财公告正文 + PDF 直链。返回 (pdf_url, text)。
    JS 渲染的公告详情页（data.eastmoney.com/notices/detail/...）curl 拿不到正文，
    必须走这个 np-cnotice-stock 内容 API。投资者关系活动记录表（管理层最新
    经营数据）也在这里取。"""
    url = (f"https://np-cnotice-stock.eastmoney.com/api/content/ann"
           f"?art_code={art_code}&client_source=web&page_index=1")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    raw = urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "ignore")
    d = json.loads(raw).get("data", {})
    pdf = d.get("attach_url") or ""
    content = d.get("notice_content") or ""
    text = re.sub(r"<[^>]+>", "", content)
    text = html.unescape(re.sub(r"\s+", " ", text)).strip()
    return pdf, text


def download_cninfo_pdf(url, out_path):
    """巨潮公告/年报 PDF 直链下载：https://static.cninfo.com.cn/finalpage/YYYY-MM-DD/<id>.PDF
    用搜索引擎 site:static.cninfo.com.cn 找直链。"""
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as response:
        raw = response.read()
    with open(out_path, "wb") as destination:
        destination.write(raw)
    return out_path


def cninfo_topsearch(keyword, max_num=10):
    """巨潮 topSearch：按代码/名称/拼音查 orgId 等（拼 hisAnnouncement 的 stock 参数必需）。
    返回 [{code, orgId, zwjc, category, ...}]；沪市 orgId 形如 gssh0600054，
    深市常为纯数字（如 301308→9900048787）。"""
    url = "http://www.cninfo.com.cn/new/information/topSearch/query"
    data = urllib.parse.urlencode({"keyWord": keyword, "maxNum": max_num}).encode()
    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"})
    raw = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
    return json.loads(raw)


def _cninfo_query(stock, searchkey, se, page, pagesize, column):
    """内部：巨潮 hisAnnouncement/query 单次请求。返回 ([(date,title,adjunct_url)], has_more)。"""
    import datetime
    url = "http://www.cninfo.com.cn/new/hisAnnouncement/query"
    data = urllib.parse.urlencode({
        "pageNum": page, "pageSize": pagesize, "column": column, "tabName": "fulltext",
        "plate": "", "stock": stock, "searchkey": searchkey, "secid": "",
        "category": "", "trade": "", "seDate": se, "sortName": "", "sortType": "",
        "isHLtitle": "true"}).encode()
    code = stock.split(",")[0]
    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded",
        "Referer": "http://www.cninfo.com.cn/new/disclosure/stock?stockCode=" + code})
    raw = urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "ignore")
    js = json.loads(raw)
    rows = []
    for a in js.get("announcements") or []:
        d = datetime.datetime.fromtimestamp(a["announcementTime"] / 1000).strftime("%Y-%m-%d")
        rows.append((d, html.unescape(re.sub(r"</?em>", "", a.get("announcementTitle", ""))),
                     a.get("adjunctUrl", "")))
    return rows, bool(js.get("hasMore"))


def cninfo_announcements(stock="600054,gssh0600054", searchkey="", se="2026-01-01~2026-12-31",
                         page=1, pagesize=30, column="sse"):
    """巨潮资讯公告查询（POST）单页版。返回 [(date, title, adjunct_url)]。
    stock：`<6位代码>,<orgId>`——orgId 用 cninfo_topsearch() 查；column：沪市 "sse"、深市 "szse"。
    adjunct_url 是 finalpage/YYYY-MM-DD/<id>.PDF 相对路径，拼 https://static.cninfo.com.cn/ 下载。
    searchkey 可过滤关键词（如 "中期"、"三季度"）；seDate 格式 'YYYY-MM-DD~YYYY-MM-DD'。
    区间翻页定位定期报告用 cninfo_announcements_paged()。"""
    rows, _ = _cninfo_query(stock, searchkey, se, page, pagesize, column)
    return rows


def cninfo_announcements_paged(stock, se, searchkey="", column="sse", pagesize=30, max_pages=10):
    """巨潮公告区间翻页检索：按 adjunctUrl 去重，返回 [(date, title, adjunct_url)]。
    定位定期报告（年报/季报/业绩预告）首选；pageSize=30 稳定（50 时服务端翻页会重复返回）。"""
    seen, rows, page = set(), [], 1
    while page <= max_pages:
        batch, has_more = _cninfo_query(stock, searchkey, se, page, pagesize, column)
        if not batch:
            break
        for item in batch:
            if item[2] in seen:
                continue
            seen.add(item[2])
            rows.append(item)
        if not has_more:
            break
        page += 1
    return rows


def em_appointed_disclosure(security_code):
    """东财定期报告预约披露：该股近几期报告的预约/实际披露时间列表。
    字段：REPORT_TYPE / REPORT_YEAR / REPORT_DATE / FIRST_APPOINT_DATE /
    APPOINT_PUBLISH_DATE / ACTUAL_PUBLISH_DATE。
    ACTUAL_PUBLISH_DATE 为空只说明此接口无实际日期，回交易所核实正式披露状态。"""
    url = ("https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_PUBLIC_BS_APPOIN"
           "&columns=ALL&filter=(SECURITY_CODE%3D%22" + security_code + "%22)&pageSize=20"
           "&sortColumns=REPORT_DATE&sortTypes=-1")
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Referer": "https://data.eastmoney.com/"})
    raw = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
    js = json.loads(raw)
    return (js.get("result") or {}).get("data") or []


# 年报全文提取（macOS 无 pdftotext）：
#   使用项目已有的 PyMuPDF 或 pypdf，先核实依赖，文本为空时检查扫描页。
#   from pypdf import PdfReader; text = "\n".join(p.extract_text() or "" for p in PdfReader(path).pages)
# 年报"经营情况讨论"章节重点检索词：设计产能 / 产能利用率 / 产销量情况 /
# 主要控股参股公司 / 持股比例 / 未来发展的展望
