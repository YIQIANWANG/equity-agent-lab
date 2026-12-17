# 东财研报 / 北向持仓 / F10 股东基金 / AH 溢价 API 速查（2026-08-22 逐条验证）

全部免登录，带浏览器 UA + Referer（`https://data.eastmoney.com/report/` 或 `https://so.eastmoney.com/`）。

## 1. 券商研报列表 + 盈利预测（reportapi.eastmoney.com）

```
https://reportapi.eastmoney.com/report/list?cb=cb&pageSize=50&beginTime=2026-06-01&endTime=2026-08-22&pageNo=1&fields=&qType=0&orgCode=*&code=002460
```
- **code 必须裸代码**（`002460`）；`002460.SZ` → 0 条；`code=*&rcode=002460` → 0 条。
- qType=0 为个股研报（A股）；H股代码（01772）与 qType=1 组合均返回空（H股研报库暂无）。
- 返回 JSON（剥 `cb(` 前缀）`data[]` 关键字段：
  - `publishDate` / `orgSName`（券商）/ `emRatingName`（买入/增持等）/ `title`
  - `predictThisYearEps` / `predictNextYearEps` / `predictNextTwoYearEps`（EPS 预测，可换算 PE）
  - `indvAimPriceT`（目标价，多数研报为空）
  - `infoCode`（AP 开头，可拼 `https://data.eastmoney.com/report/info/<infoCode>.html` 看摘要）
- 用途：查"最新券商评级/目标价/盈利预测"，比 vibe-trading get_research_reports（偶发 400）稳。
- 实测：赣锋 2026-01-01~08-22 共 6 份（东吴×4、华鑫、国信），8 月无新增——直接回答"8月研报未查到"。

## 2. 北向持仓（datacenter-web.eastmoney.com）

```
https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_MUTUAL_HOLDSTOCKNORTH_STA&columns=ALL&filter=(SECURITY_CODE%3D%22002460%22)&pageSize=3&sortColumns=TRADE_DATE&sortTypes=-1&source=WEB&client=WEB
```
- 只返回**最新季度**一期（2026-06-30）；TRADE_DATE 过滤不补历史，环比增减用十大股东口径对比。
- 字段：`HOLD_SHARES`（股数）、`HOLD_MARKET_CAP`、`A_SHARES_RATIO`（占A股）、`TOTAL_SHARES_RATIO`（占总股本）、`FREE_SHARES_RATIO`（占自由流通）。
- 对比样本：赣锋 2026-03-31 十大股东口径 8158.9 万股(3.89%) vs 2026-06-30 北向 6922.6 万股(占总股本3.30%) → Q2 减持约 1236 万股。
- 不存在的 reportName 会报 `"报表配置不存在",code:9501`（RPT_AH_STOCK / RPT_AH_STOCK_PRICE 均不存在）——先小 size 试探。

## 3. 十大股东 + 基金持仓（EM F10，emweb.securities.eastmoney.com）

```
https://emweb.securities.eastmoney.com/PC_HSF10/ShareholderResearch/PageAjax?code=SZ002460
```
- **code 带后缀**（`SZ002460`）——与 reportapi 相反，别混用。
- `sdgd`：十大股东。字段 `END_DATE / HOLDER_NAME / HOLD_NUM / HOLD_NUM_RATIO / HOLD_NUM_CHANGE`。HKSCC NOMINEES 是 H 股存托、香港中央结算有限公司是北向。
- `jjcg`：基金持仓明细（**每行一只基金**）。字段是 `TOTAL_SHARES / HOLD_VALUE / TOTALSHARES_RATIO`，**没有** HOLD_NUM——需按 REPORT_DATE 聚合（基金数、持股合计、市值合计）。
- 实测：赣锋 2026-06-30 共 50 只基金持 7685.28 万股 / 50.26 亿。

## 4. AH 溢价

- 无现成 API（RPT_AH_STOCK 不存在）；同花顺 basic.10jqka.com.cn/<code>/worth.html 有一致预期（机构家数+预测净利），但无反爬保证。
- 自算：qt.gtimg.cn 一次拉 A+H（`q=sz002460,hk01772`，GBK→UTF-8），A 股 54.12 / H 40.60 港元，按 1 港元≈0.92 元 → H 折 37.35 元 → AH 溢价 ≈ (54.12/37.35-1) ≈ 44.9%。
- 历史区间：搜文章报道数据点（腾讯新闻 2026-06-08"约32%"、搜狐 2025-02"70.78%"、B站复盘"历史最高168.4%"），标注各自时点与计算口径。

## 5. 搜索/抓取降级链（本会话验证）

- 检索无结果时，改用交易所公告、公司投资者关系页和当前获准的其他公开检索渠道。
2. 业绩预告/年报的**公告原文**优先搜巨潮 PDF 直链：`site:static.cninfo.com.cn` + 公司名 + 公告名（如"盐湖股份 2026年半年度业绩预告"），PDF 摘要即含关键数字。
- 文章正文不可读时优先改取对应原始披露，未取得的材料留空并注明。
4. 东财搜索 API 的 sort 必须 `default`（`sort=time` 会忽略关键词返回泛新闻）。
