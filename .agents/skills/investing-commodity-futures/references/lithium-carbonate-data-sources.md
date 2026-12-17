# 碳酸锂（广期所 GFEX）数据源与周期快照（2026-08-22 实测）

## 品种要点
- 广期所上市 2023-07-21，1 手 = 1 吨，报价元/吨；电池级主交割、工业级贴水交割
- **一手保证金 ≈ 现价×1吨×实收12% ≈ 1.9 万**（15.9 万价格时）——高价品种，1 万资金开不了仓、2 万风险度 95%，与玉米（2,200-2,800 元/手）完全不同
- 季节性（第六时钟）：**金九银十备货 + Q4 储能并网抢装 = 需求旺季**，8-9 月排产环比 +5.71%~+7.4%；Q1 春节淡季——新能源品种，不是农产品年历
- 主力合约代码如 LC2701；主连 lcm

## 行情数据通道（2026-08 全部实测通过）

### 1. 东方财富（广期所 = MktNum 225，不是 118/142！）
```bash
# 实时：push2.eastmoney.com/api/qt/stock/get?secid=225.lcm&fields=f43..f60,f170
# 历史日线（主连 749 根全覆盖）：
curl -s -m 20 -A "Mozilla/5.0..." "https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=225.lcm&klt=101&fqt=0&lmt=750&end=20500101&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57"
```
- 限流特征：首次请求成功 → 随后空响应（exit 52 / 空 body / -o 不落盘）→ 等 1-5 分钟恢复；大 lmt（750）比小 lmt 更易触发。恢复后优先小 lmt 分段拉
- 合约代码：具体月份小写（lc2609）；secid 格式 `225.<合约>`；期权 `226.lc2610-C-100000`

### 2. 新浪实时（内盘期货用 nf_ 前缀；hf_ 前缀返回空！）
```bash
curl -s "https://hq.sinajs.cn/list=nf_LC2701,nf_LC2609,nf_LC2611" -H 'Referer: https://finance.sina.com.cn' | iconv -f GBK -t UTF-8
# 字段：名称,昨结算,开,高,低,收,?,?,结算,持仓,成交量,...
```
- 月差结构一次拉全月：`nf_LC2609,nf_LC2610,...,nf_LC2709`（主力辨识看持仓量最大）
- 新浪搜索/期货频道页面被 403/重定向拦截，但 hq.sinajs.cn 和 K 线接口可用

### 3. 新浪历史日 K（单合约维度）
```bash
curl -s "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20t=/InnerFuturesNewService.getDailyKLine?symbol=LC2701" -H 'Referer: https://finance.sina.com.cn'
```
- 返回 `/*<script>...*/var t=([...])`，解析用 `t.find('[')` 到 `t.rfind(']')+1` 切片再 json.loads（尾部有 `;` 干扰）
- 单合约只覆盖该合约生命周期（如 LC2701 从 2026-01-19 起）；拼完整历史用多个合约（LC2501→LC2601→LC2701）拼接，注意主连换月
- 字段：d=日期 o/h/l/c=开高低收 v=量 s=结算

### 4. 广期所官网接口（仓单 + 持仓排名，官方数据源）
- 入口页数据全是 JS 加载（curl 页面无数字），接口路径藏在 `/gfex/xhtml/js/hqsj_tjsj.js` + `allApi.js`（channelCodeObj / channelidObj）
- 接口统一 `http://www.gfex.com.cn/u/interfacesWebXxx/loadList`，POST form，需 `-H 'Referer: http://www.gfex.com.cn/'`；**注意是 http 不是 https**
- **仓单日报**：`/u/interfacesWebTdWbillWeeklyQuotes/loadList`，参数 `gen_date=20260821&variety=lc`（yyyyMMdd 日粒度有数据；yyyyMM 月粒度返回空）
- **日成交持仓排名**：`/u/interfacesWebTiMemberDealPosiQuotes/loadList`，参数 `variety=lc&trade_date=20260821&contract_id=lc2701&trade_type=0&data_type=2(多单)/3(空单)/1(成交量)`；先调 `/loadListContract_id`（同参数）拿当日有数据的合约列表
- 品种代码小写：碳酸锂 lc、工业硅 si

## 现货/基本面数据源
- **SMM news.smm.cn：必须 `curl --compressed`**（gzip 未解压会得到乱码/压缩字节）；日评文章（news/smm.cn/news/1040xxxxx）含宏观+金属日评可读；行情页 hq.smm.cn 需登录（现货均价拿不到精确值，靠媒体转载/搜索快照）
- **生意社 100ppi.com：WAF 拦截**（返回 660 字节验证页），参考价/基准价序列只能靠搜索引擎快照或带 cookie 重试
- **东财资讯搜索 API**（新闻检索主力）：
```bash
curl -s --compressed "https://search-api-web.eastmoney.com/search/jsonp?cb=cb&param=<urlencode的JSON>" -H 'Referer: https://so.eastmoney.com/'
# param={"uid":"","keyword":"关键词","type":["cmsArticleWebOld"],"client":"web","clientType":"web","clientVersion":"curr","param":{"cmsArticleWebOld":{"searchScope":"default","sort":"default","pageIndex":1,"pageSize":15,"preTag":"<em>","postTag":"</em>"}}}
```
- **sort 用 "default"（相关度）**：精准命中品种新闻；sort="time" 返回全站最新噪音（紫金矿业分红刷屏）。多词查询匹配松，单关键词+相关度更好
- 命中文章正文可 curl 直抓（finance.eastmoney.com/a/xxx.html），正文在「来源：」之后
- **Tavily web_search 432 限流时的备胎**：`mcp__vibe_trading__web_search`（DuckDuckGo/Google/Bing/Brave 多后端），实测稳定可用；web_extract 也走 Tavily 同样限流
- Bing/百度/搜狗 curl 直连均被拦；360 搜索（so.com）可出摘要但链接是 JS 重定向；子代理可用「百度移动端 m.baidu.com」拿到标题列表

## 周期快照（2026-08-22 基准，17 节报告用）
- **完整轨迹**：2023-07 上市 21.5 万 → 2023-12 首轮底 10.2 万 → 2024-03 反弹 12 万 → 2024-10 低点 7.1 万 → **2025-05/06 大底 5.85 万** → 2025Q4 加速 → 2026-01 高点 16.6 万 → 2026-02 回调 12.6 万 → **2026-05-13 高点 20.98 万** → 2026-07-20 低点 13.78 万 → 2026-08-21 收 15.87 万
- **成本曲线（2026）**：盐湖 3-6 万（藏格成本 4.22 万）→ 自有锂辉石/云母 6-12 万（枧下窝 ~10 万）→ **外购精矿加工 14.97 万（边际成本，微亏 423 元）**；行业现金中枢 6-7 万；智利进口到岸 14.4-14.5 万
- **关键事件链**：2025-07 国储收储 3 万吨（溢价 5%，⚠仅媒体消息无官方文件）→ 2025-08-09 宁德枧下窝停产（10 万吨/年，采矿证到期，占全国 8-10%）→ 2025 反内卷 → 2026-01 出口退税下调抢出口 → 2026-02-25 津巴布韦断供 → 2026-05-20 Bald Hill 复产 → 2026-06 枧下窝复产推进（安证 6/29，环评 8/17-28 公示）→ 2026-07-02 开放境外交易者 → 2026-07-17 电池消费税公告（9/1 起锂电 2%、2027 年 4%）→ 2026-07 智利港口罢工
- **供需（2026）**：缺口 12-21 万吨 LCE（中信建投 12 万/供需比 94.8% 2021 年来最低；上证报全球需求 232-241 万 vs 供给 220.2 万）；国内缺口 4.7 万吨（国投）；Q4 缺口峰值；2027 中性缺口 1.5-9.9 万吨（供给增量 64 万 vs 需求增量 54-62 万）
- **库存**：SMM 连续 15-16 周去库，4 月底 14.34 万 → 8 月中 9.39 万吨（-34.5%）；冶炼厂库存 1.44 万吨极低；富宝口径 7.65 万吨（连续 16 周）
- **需求**：2026 全球锂电 3,153GWh（+36.6%）；储能超越动力成第一大增量（1-7 月储能电池销量 +78.6%）；8 月锂电排产 304GWh（环比 +7.4%、同比 +127%）、储能电芯占比 41.4%；新能源车 7 月占比 60.4% 首破 60%；全年预计 1,900 万辆（+15.2%）
- **资金结构（8/21）**：LC2701 前 20 席位净空 5.1 万手（空头增仓更多）；现货贴水期货 -2,200~-8,700（期货定价远期）；仓单 8 月增 1.2 万吨（产业 15 万上方套保锁利）
- **主流观点**：中信建投 H2 15-20 万/Q4 缺口峰值；花旗 Q3 15→25 万；高盛周期类 2020-2021；华鑫 3 年内由紧平衡转短缺；空方核心=2027 供给释放（枧下窝 Q3-Q4、Bald Hill Q4、大中矿业 2026H2 投产 13 万吨/年）

## 新手操作要点（1-3 万资金）
- 一手保证金 1.9-2.4 万：1 万资金无法开仓；2 万 1 手风险度 95% 不建议；3 万 1 手风险度 63% 仍超保守线，只在低位左侧+严止损下考虑
- 爆仓价（3 万、1 手 @158,000、12%）：P = (30000-158000)÷(0.12-1) ≈ 14.55 万，跌 8.5% 即强平
- 替代：LC 期权（亏损封顶=权利金）或锂矿股/ETF（A 轨）
- 主力合约天量持仓（35 万手）多空博弈剧烈；远月 LC2705 贴水结构+避开交割月，左侧首选
