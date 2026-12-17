# PDF 重生成验证（Chrome headless + pdfplumber，实测 2026-08）

报告快照更新/系列重写后重新生成 PDF 的验证要点。配套 原系列排版工具 的生成流程。

## 1. FontBBox 噪音（必读）

pdfplumber 解析 Chrome 渲染的 PDF 时，向 **stderr** 刷海量：

```
Could not get FontBBox from font descriptor because None cannot be parsed as 4 floats
```

一次 --meta 验证可达 7 万+ 字符，淹没输出窗口。**这是无害噪音**：

- 验证命令加 `2>/dev/null` 过滤，或丢弃 stderr 只看 stdout 的 JSON
- 不要被它吓到以为 PDF 坏了；真正看的是 JSON 里的 `page_count` / `likely_scanned_pages`

## 2. 输出过大时的替代验证法（推荐）

大 PDF（90 页系列）的 --meta 每页一个条目、--text 全量文本，直接读会刷爆上下文。
写独立小脚本用 pdfplumber 提取文本核对关键数字：

```python
import pdfplumber, re, sys
for path in sys.argv[1:]:
    with pdfplumber.open(path) as pdf:
        text = re.sub(r"\s+", "", "".join((p.extract_text() or "") for p in pdf.pages))
    checks = {"441.00": text.count("441.00"), "13.5x": text.count("13.5x"),
              "550": text.count("550"), "14.1": text.count("14.1")}
    print(f"{path} | {len(pdf.pages)}页", checks)
```

**关键**：数字、百分号、小数点不受康熙部首兼容字符映射影响，**可直接 count 精确匹配**；
中文关键词才需要归一化映射表（⻓→长 等）。所以验证更新是否落盘，用数字核对，不用中文。

**⚠️ 两个"数字直接 count"的例外（实测 2026-08，医渡科技报告验证）**：
1. **千位分隔符**：报告原文写 `7,270.9` 时，`text.count('7270.9')` 返回 0——假警报。验证脚本在去空白后**先 `.replace(',', '')` 再去 count**（中文财经报告习惯带千位分隔符，英文数字串同理）。
2. **pdf_read.py --text 的输出结构**：其 JSON 是 `{"page_count": N, "pages": ["第1页文本", ...]}`，**不是 `{"text": ...}`**——解析取错字段会得到 0 字符、全部关键数字 ❌。正确：`text = ''.join(data['pages'])`。归一化顺序：去空白 → 去逗号 → 兼容字符映射 → count；人名/术语（如"宫盈盈"）也应列入检查项，比只查数字更能抓住整段丢失。
3. **CJK 兼容字形假失败（2026-08-19 小米案例）**：pypdf 提取中文可能输出兼容字形（⾸⽇⽊ 代替 首日木），精确 count 中文标题/副标题（如「财报后首个交易日市场反应」「25岁退休的用户」）返回 0 是假警报——用 `unicodedata.normalize('NFKC', text)` 归一化后再 count，或改用子串关键词（「市场反应」「退休」）模糊确认。验证「新增小节/副标题是否落盘」时必须注意此点；数字、百分号、小数点不受兼容字形影响，可直接 count。**正文 [n] 引用残留的判定**：`text.count('[')` 会把 Sources 块的 [1]..[32] 也算进去，正确做法是先 `text.find('Sources')` 截断正文段再 count

## 3. 页数对比

重生成后的页数应与旧版一致（母本 15 页、系列 90 页这类基准）。页数突变说明排版异常：
表格过宽、超长 unbreakable 元素、误删章节标题导致结构变化。

## 4. 交付与清理

使用任务专属临时目录。检查待交付文件名、版式与页码。仅清理本次任务的中间产物，保留用户已有版本。

## 5. 数字来源与验算联动

- 快照更新的新数字先用 qt.gtimg.cn 收盘价确认（时间戳字段验证时效）
- 派生数字（PE/市值/股息率）在 md 里改完后，PDF 验证时用同批数字 count——md 与 PDF 双端一致才算完成
