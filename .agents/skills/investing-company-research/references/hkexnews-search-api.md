# HKEXnews 披露易 API：港股公告/年报检索（2026-08 实测）

中国大陆网络可直连 www1.hkexnews.hk。两条端点即可完成"按股票代码+日期区间找公告/年报 PDF"，是富途/10jqka 公告列表页不完整时的权威全量来源。

## 1. 股票代码 → stockId

```bash
curl -s "https://www1.hkexnews.hk/search/prefix.do?callback=callback&lang=ZH&type=A&name=2158&market=SEHK"
```

返回 JSONP：`callback({"more":"1","stockInfo":[{"stockId":1000072229,"code":"02158","name":"醫渡科技"},...]});`
stockId 是 10 位内部 ID（医渡科技=1000072229），非股票代码本身，是 titleSearchServlet 的必需参数。

## 2. 公告区间检索

```bash
curl -s "https://www1.hkexnews.hk/search/titleSearchServlet.do?sortDir=0&sortByOptions=DateTime&category=0&market=SEHK&stockId=1000072229&documentType=-1&fromDate=20260401&toDate=20260531&title=&searchType=0&t1code=-2&t2Gcode=-2&t2code=-2&rowRange=100&lang=zh"
```

- fromDate/toDate 格式：YYYYMMDD
- 全量公告：`searchType=0` 且 `t1code=-2`。若 `t1code=40000` 会把结果过滤成单一文档类型（如只返回年报）——需要时当过滤技巧用，默认别带
- **解析坑：返回的 `result` 字段是 JSON 编码字符串**，需二次解析：
  ```python
  import json
  d = json.load(open('resp.json'))            # 外层
  rows = json.loads(d['result'])              # 内层才是数组
  ```
  直接当 list 遍历会拿到 `'['` 这种字符串（实测踩坑，AttributeError: 'str' object has no attribute 'get'）

每条记录字段：`DATE_TIME`（"24/07/2026 18:24"）、`TITLE`（如"2026年度報告"、"截至二零二六年七月三十一日止股份发行人的证券变动月报表"）、`FILE_LINK`（"/listedco/listconews/sehk/2026/0724/2026072401123_c.pdf"）、`FILE_INFO`（"9MB"）、`STOCK_CODE`。
PDF 完整地址 = `https://www1.hkexnews.hk` + FILE_LINK（`_c.pdf`=中文，`_e.pdf`=英文）。

## 3. 典型用途

- 找年报/业绩公告/月报表/回购公告：按代码+区间拉全量，按 TITLE 过滤
- **验证"某期间无某类公告"**：区间检索为空即无动作——用来确认媒体口径（如"累计回购34次"）是否已过时，或公司是否在 4-8 月停了回购
- 港股公司公告清单比 10jqka/富途页面更全更权威

## 4. PDF 文本提取（无 pdftotext 环境）

```bash
uv run --with pymupdf python3 -c "
import os
import pymupdf
doc = pymupdf.open('/path/to.pdf')
out = []
for i, page in enumerate(doc):
    out.append(f'===PAGE {i+1}===')
    out.append(page.get_text())
from pathlib import Path
scratch = Path(os.environ['TMPDIR']) / 'hkex-extract'
scratch.mkdir(parents=True, exist_ok=True)
(scratch / 'out.txt').write_text('\n'.join(out), encoding='utf-8')
"
```

新版推荐 `import pymupdf`（fitz 别名会告警但可用）。年报常见 200-300 页 / 20 万字符，提取后 grep 关键节：`財務概要`、`購買、出售或贖回本公司之上市證券`、`管理層討論及分析`、`財務報表附註`。

## 5. 港股年报数据要点（实测：医渡科技 2158 FY2026）

- **历史财务数据（5 年收入/净利/资产负债）**：最新年报末尾"財務概要"一节一次拿全（FY2022-FY2026），比逐年年报翻页快且口径最新
- **注意会计重列**：早期年报最初披露口径可能与最新年报财务概要不同（医渡科技 FY2023 收入最初披露约 9.16 亿，最新年报财务概要为 8.05 亿；FY2022 收入 12.37 亿含惠民保保费代收代付总额列示因素）。引用历史数字务必标注"最新年报财务概要口径"
- **回购**：业绩公告/年报"购买、出售或赎回本公司上市证券"一节含逐月购回明细（股数/最高最低价/总代价港元），媒体统计用该表加总校验；3 月末库存股总数亦在此披露；确认后续无回购 → 用 §2 API 做区间检索
- **派息**：官方公告给建议/批准（AGM 日期）、记录日期、预计派付日、暂停过户期；除净日（ex-date）由行情数据源（同花顺 F10/雅虎财经）确认，公告本身通常不写
- **业务运营数据**（YiduCore、客户数等）：业绩公告"业务回顾"+"核心財務及營運數據"页；分部收入/毛利率：业绩公告财务摘要 + 附注 3 分部资料
- **业绩公告 vs 年报的分工（蜜雪2097实测修正，2026-08）**：业绩公告含损益表/资产负债表/全面收益表/EPS附注/派息声明/门店变动表，但**通常不含综合现金流量表**——经营/投资/融资现金流只在正式年报（蜜雪2025年报第115-117页）。所以：损益表+资产负债表 → 业绩公告（3月底，~500KB，提取快）；现金流量表 → 年报（4月中下旬，~4MB）。年报开头还有"財務摘要"5年表（第5-6页：收入/毛利/净利/EPS/总资产/总负债/权益/现金及银行结余/FVTPL理财），一次拿全历史口径；招股书（若已上市）"歷史財務資料概要"覆盖上市前年份，与年报財務摘要交叉验证
