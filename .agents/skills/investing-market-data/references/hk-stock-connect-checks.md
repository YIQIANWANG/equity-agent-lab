# 港股通资格 × 南向持股 × 港美双上市 核查配方

回答「XX 在不在港股通」「还有哪些像 XX 这样的港美双上市/同权公司」这类问题的完整数据链。全部免登录、可脚本化、已实测。**名单每次现场重跑、勿背诵历史结果**——港股通每半年大调 + 季度小调（调整生效日通常为周一）。

## 1. 港股通标的官方名单（上交所，权威最新）
- 页面（含「更新日期」，跟随每期调整）：`https://www.sse.com.cn/services/hkexsc/disclo/eligible/`
- Excel 直下（须带 Referer，返回老式 .xls / CDFV2 格式）：
```bash
curl -s "https://query.sse.com.cn/commonExcelDd.do?sqlId=COMMON_SSE_JYFW_HGT_XXPL_BDZQQD_L&keyword=" \
  -H "Referer: https://www.sse.com.cn/services/hkexsc/disclo/eligible/" \
  -H "User-Agent: Mozilla/5.0" -o sse_hgt.xls
```
- 解析：`uv run --with pandas --with xlrd python3 -c "import pandas as pd; df=pd.read_excel('sse_hgt.xls')..."`；转一份 csv 后可用标准库 csv 后续读取
- 实测样本：2026-09 版 690+ 条（2026-09-28 实测 694 条，含 ETF 等非个股标的；每期调整量级约 50 进 / 15 出）

## 2. 南向持股全量表（东财，第二独立路径）
```
https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_MUTUAL_HOLD_DET&columns=ALL&pageSize=500&pageNumber=N&sortColumns=HOLD_MARKET_CAP&sortTypes=-1&filter=(HOLD_DATE='YYYY-MM-DD')
```
- **pageSize 硬上限 500、超限不报错只截断**——拉全必须翻页（实测 3 页 ≈ 660 只）；判定「某股不在」前先确认已拉全（pageSize=3000 只会返回第一页 500 行）
- 同一股票常出现两行（参与者 A00003 / A00004）——合计口径需去重合并；港交所合并口径与东财参与者口径数值不同，引用时注明
- 用法：与上交所名单交叉验证（都命中 = 在通无疑）；单股时序可查南向持股变动（港交所公开数据保留期约 12 个月）

## 3. 港美双上市识别 + ADS 比例（腾讯快照）
- 美股快照内嵌「1:x」ADS 比例字段（正则 `1:\d+` 抓取，位置随个股浮动，见[美股字段](quote-fields.md)）
- 价格反推验证：`港股价 ≈ 美股价 × USDHKD ÷ x`，偏差 <5% 即比例可靠（>5% 须查是否比例调整过或股价口径不同）
- 批量拉美股快照分小批（每批 ≤6 代码、间隔 0.3s），超大批次有整体返回空的风险

## 4. 港交所名称后缀 → 上市状态 → 港股通资格（关键推理链）
- `-S` = 第二上市（Secondary Listing）→ **不满足港股通纳入条件**；`-SW` = 第二上市 + WVR；`-W` = 同股不同权（WVR）；无后缀 = 主要上市（转双重主要上市后 -S 标记移除）
- 实测结论（2026-09 全量核对）：在港股通的港美双上市股共 18 家、全部无 -S 后缀（含 2025 年新上市的禾赛/小马智行/文远知行、2026 年转入的网易/百度）；凡带 -S 的（京东/携程/腾讯音乐/蔚来/华住/新东方/万国/奇富/微博/汽车之家）均不在名单，该 10 家与 Wind 同日口径一致；另有 8 家无 -S 但未入通（宝尊电商/BOSS直聘/富途控股/陆控/知乎/涂鸦智能/金融壹账通/诺亚控股），多属指数筛选或个案因素——别一概归因于 -S
- **可跟踪催化剂（两条路径）**：① 自愿转换——「第二上市 → 双重主要上市」是纳入港股通的前置事件（先例：阿里、百度 2026 年转换后入通；市面常见「拟转换以纳入港股通」公告）；② 被动转换——**19C.12「交易重心转移」**：某财年在港交所成交量占比 ≥55% 即强制转换（宽限 12 个月、可提前完成）。首例：网易 2026-03 触发 → 2026-06-30 提前完成、撤销 S → 2026-09 入通。→ 港股流动性大的 -S 公司（京东/携程/蔚来等）都应按「潜在转入」跟踪

## 5. 输出纪律
- 「同权」结论分两层：① 美股挂牌的是普通股还是 ADS——无「1:x」字段 = 普通股直接两地挂牌（极罕见；已证实例：百胜中国 YUMC，官方口径 "common stock…fully fungible"，比价直接按汇率）② ADS 比例（仅换算系数、不影响经济权利；比价换算：港股价 ≈ 美股价 × x ÷ USDHKD）
- 港股通持有份额不可跨市场搬运（中登名义持有）——「同权」的实际含义是经济权利一致 + 两地价格可互算，不是可互换

## 6. 第三方交叉源与 opencli 用法（2026-09 实测）
- AAStocks「在港第二上市」页：`http://www.aastocks.com/tc/stocks/market/second-listing.aspx`（含港美两地比价列，可作联动性证据）
  - JS 渲染，普通 fetch 只得免责声明；用 opencli 抓：`opencli browser <会话> open "<URL>?page=N" --window background` + `opencli browser <会话> eval "document.body.innerText"`；翻页直接改 URL 参数 `?page=N`（共 2 页）
  - 注意：该列表**不完整**（漏禾赛/小马智行/文远知行/百济神州/亚盛医药/富途/金融壹账通等），且对个别公司（知乎/诺亚）折算比例用错——只作交叉参考，勿当全集
- Wind 媒体口径（21财经 2026-09-18）：10 家第二上市 + 24 家双重主要上市——与本文实测互为校验
