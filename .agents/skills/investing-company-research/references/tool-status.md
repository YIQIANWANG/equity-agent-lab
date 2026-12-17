# 随包工具：用途、调用与已知限制

## 一、运行根目录与调用

以本入口 `SKILL.md` 所在实体目录为工作目录。采集、计算和审核脚本均在本目录。

基础入口：

```text
python3 -B tools/ashare_data.py --help
python3 -B tools/twstock_data.py --help
python3 -B scripts/financial_rigor.py --help
python3 -B scripts/financial_rigor.py cross-validate --help
python3 -B scripts/report_audit.py --help
python3 -B scripts/extract_pages.py <原件PDF绝对路径> <工作包逐页JSONL绝对路径> <工作包全文TXT绝对路径>
python3 -B tests/test_financial_rigor.py
python3 -B tests/test_report_audit.py
python3 -B tests/test_validation_contracts.py
```

这些是真实命令，**不保证数据正确或完成业务核验**。`financial_rigor.py cross-validate` 的实际参数是 `--field` 加一个 JSON 形式的 `--values`（不是旧文档写的 `--metric/--sources`）。示例金额不是任何目标公司的真实结果。

## 二、工具总表

| 文件 | 作用 | 依赖/资源 | 默认是否属于读财报主线 |
|---|---|---|---|
| `tools/ashare_data.py` | A股行情、核心财务、代码搜索、估值快照 | 标准库、`curl`、公网接口，搜索需 EASTMONEY_SEARCH_TOKEN | 财务/搜索按需；不是完整三表原件采集器 |
| `tools/twstock_data.py` | 台股财务、月营收、分红、行情与搜索 | 标准库、FinMind；可匿名或用 `FINMIND_TOKEN` | 台股按需 |
| `scripts/financial_rigor.py` | 数值比较、表达式计算、市值与估值验算、Benford、情景计算 | 标准库 | 按需；不联网取数，见已知问题 |
| `scripts/report_audit.py` | 从报告提取抽检数字，按填入的核验值出判决 | 标准库 | 辅助提取清单；不自动联网核实，不可自动准出 |
| `scripts/em_apis.py` | 东财/巨潮公告检索、orgId、下载及预约披露封装 | 标准库、公网接口 | 原件检索按需；是函数库，无 CLI |
| `scripts/extract_pages.py` | PDF 逐页 JSONL 与全文提取 | PyMuPDF（pymupdf / fitz） | 取得原件后按需；不含 OCR |

表中只列采集与财报工具。行情快照用 `scripts/qt_quote.py`，来源索引用 `scripts/sources.py`，PDF 元数据和表格用 `scripts/pdf_read.py`（需要 pypdf 和 pdfplumber）。仅按任务选择所需工具。

## 三、辅助资源

- `tests/test_financial_rigor.py`、`tests/test_report_audit.py`、`tests/test_validation_contracts.py` 是工具自身的回归测试，**不是**对当前公司数据的审核；最后一份同时验证本目录验算器与审核器。
- 多数工具只用标准库；A 股脚本通过 PATH 查找 curl。
- 先检查本次环境内的 PyMuPDF、pypdf 和 pdfplumber。不为此自动装环境或下浏览器。
- 包内不含 `.env`、token、登录态、用户日志。需要凭据的工具必须单独授权。

## 四、已修复问题与剩余限制（2026-11-25）

以下修复均以虚构输入做离线回归，不代表具体公司的财务数据已经验证。

1. **十进制算式不再先走浮点。** 数字字面量先转 Decimal，按 28 位精度计算；兼容旧调用方，函数返回值仍为 float，打印的“精确值”保留 Decimal 结果。`0.1 + 0.2` 返回 `0.3`，超大整数中间运算不再先丢精度。除零、非法表达式及非有限结果返回失败。
2. **来源比较覆盖负数、零和缺值。** 至少需要两个有效来源；缺值、布尔值及 NaN/Infinity 均不能判一致。两两偏差按 `abs(a-b) / max(abs(a), abs(b))` 计算，两个零为一致，默认容差 1%。不同来源值不再取中位数，保留的 `consensus` 字段仅在全部原值相等时给值，其余返回 `None`。
3. **证据不完整或冲突不能 PASS。** 每条核验记录必须有报告值和两个名称明确且不同的来源值；无记录、缺来源、非有限数或任一来源冲突均返回 FAIL。两来源名称不同不代表真正独立，仍需查原件。`total` 为提交条目数，`unverified_count` 为证据不完整条目数；`warn_items` 中的来源冲突同时计入 `fail_items`。
4. **提取保留零值及空单元格的位置。** 空本期列不会把上期数字左移，空首列表头也保留位置。提取仍是启发式工具，不能保证识别报告内全部数字，必须对原件与表头核验。
5. **CLI 不再以成功退出掩盖失败。** `cross-validate`、`verify-market-cap`、`calc` 校验失败返回非零退出码。市值验算拒绝缺失、非有限或非正输入；原有 1%–5% 警告区间保留，不能用该区间替代关键事实复核。

剩余限制：`get_ann_content` 只取正文第一页；`cninfo_announcements_paged` 有默认页数上限；部分采集代码/期间写死；预约接口空值不能单独证明未披露。调用时提供显式参数，长文回实际 PDF。A 股脚本主要返回核心摘要，台股脚本含年度汇总和简化 ROE；这些都不等于正式三表原件。

**脚本运行成功、回归测试成功、正式审核通过，是三件不同的事。** 最终判断由人工查原文并独立复算。

## 五、复用采集与解析

`em_apis.py` 是函数库：把本技能 `scripts/` 放进模块路径后导入，或从技能根目录用 runpy 取函数。先看签名，再显式提供公司代码、orgId、交易所、时间区间与页数。

- 代码/名称 → 巨潮 orgId：`cninfo_topsearch(keyword, max_num=10)`
- 公告定位：`cninfo_announcements_paged(stock, se, searchkey='', column='sse', pagesize=30, max_pages=10)`
- 预约信息：`em_appointed_disclosure(security_code)`，仅作线索
- PDF 下载：`download_cninfo_pdf(url, out_path)`；输出父目录先备好，下载后核对实际类型
- 文本提取：按 `extract_pages.py`，扫描页与跨页表格仍需原页复核；提取为空**不等于**未披露
