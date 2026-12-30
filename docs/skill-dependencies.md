# 投研 Skill 的安装与独立验证

仓库中的 [Skill 目录](../.agents/skills/) 包含八个独立入口，每项通过同名目录的 `SKILL.md` 描述用途。新克隆无需链接用户主目录、安装个人 Skill 管理器或复制历史会话。安装 [工作台依赖](../README.md) 后即可使用随附指令与离线样例。工作台与 Desktop 共用[五项只读研究命令](../README.md#共享研究-cli)。工作台仅通过已授权的 `eal_*` 工具发起调用，加载 Skill 不会授权执行其中的任意命令。Desktop 使用 Standard 和本机审批。

策略研究引用[随项目分发的 JSON](../examples/strategies/)。无需个人笔记、已保存的历史结果或本机数据库即可运行离线示例。个人参考资料和已保存结果的迁移见[项目目录](../README.md#项目目录)。

## 手动运行辅助脚本

以下依赖仅在单独调用相应脚本时需要。运行前在仓库根目录创建本次专用临时目录并导出 `TMPDIR`，示例见下一节。脚本相对路径以各自 Skill 目录为起点。输入、输出和引用清单使用本轮专属路径。在线服务的开放范围、授权和可用性需独立核实。

| 入口 | 离线能力 | 可选依赖 |
| --- | --- | --- |
| [stock-analysis](../.agents/skills/stock-analysis/SKILL.md) | 公司与证据复核 | 使用项目查询工具，在线取数需网络 |
| [strategy-research](../.agents/skills/strategy-research/SKILL.md) | 研究设计与在线历史回测 | 使用项目的策略引擎 |
| [investing-market-data](../.agents/skills/investing-market-data/SKILL.md) | 行情格式解析与财务口径检查 | 标准库，真实查询需网络 |
| [investing-company-research](../.agents/skills/investing-company-research/SKILL.md) | 财报验算、报告抽检、引用核验 | 提取 PDF 需 PyMuPDF，表格与元数据分别用 pdfplumber 和 pypdf。部分行情辅助命令使用 curl，港股 Shell 示例还使用 Bash、iconv 和 awk |
| [investing-industry-research](../.agents/skills/investing-industry-research/SKILL.md) | 行业研究底稿初始化与校验 | 标准库 |
| [investing-valuation](../.agents/skills/investing-valuation/SKILL.md) | 估值模型、适用性和卡片结构检查 | 生成图片需用 `CHROME_BIN` 或 `--chrome` 显式指定经授权的浏览器绝对路径，速览图还用 Pillow。β 回归需 numpy，指数窗口脚本需 baostock、pandas 和网络 |
| [investing-commodity-futures](../.agents/skills/investing-commodity-futures/SKILL.md) | 中文文本规范化与报告核对 | PDF 读取使用 PyMuPDF 或 pdfplumber |
| [investing-options](../.agents/skills/investing-options/SKILL.md) | 期权组合到期损益计算 | 标准库 |

公司研究的可选辅助脚本从环境变量读取授权。台股接口支持匿名查询，注册后可提供 `FINMIND_TOKEN`。东方财富的独立搜索命令需要 `EASTMONEY_SEARCH_TOKEN`。二者均不影响工作台离线验证。禁止把凭据放入 Skill 文件、命令参数或仓库。辅助脚本不应写入 Skill 自身目录。引用核验使用 `scripts/sources.py --ledger "$TMPDIR/ledger.json"` 指定本轮清单。

## 离线复核六个扩展

在项目根目录执行。每个扩展使用独立 Python 进程，测试不调用模型或行情接口。默认通过模拟调用验证浏览器隔离参数，不会启动浏览器。单独验证真实截图须在正常用户环境中显式设置 `EAL_TEST_SKILL_BROWSER=1` 和 `CHROME_BIN`。macOS 临时 HOME 中禁用浏览器渲染。

```bash
(
  set -eu
  mkdir -p tmp
  TMPDIR="$(mktemp -d "$PWD/tmp/skills-XXXXXXXX")"
  export TMPDIR PYTHONDONTWRITEBYTECODE=1
  trap 'rm -rf "$TMPDIR"' EXIT
  PYTHON="$PWD/.venv/bin/python"
  cd .agents/skills
  (cd investing-company-research && "$PYTHON" -B scripts/selftest.py)
  for module in investing-company-research investing-market-data; do
    (cd "$module" && "$PYTHON" -B -m unittest discover -s scripts/tests)
  done
  for module in investing-company-research investing-options investing-valuation; do
    (cd "$module" && "$PYTHON" -B -m unittest discover -s tests)
  done
  (cd investing-industry-research && "$PYTHON" -B -m unittest discover -s scripts)
  (cd investing-commodity-futures && "$PYTHON" -B -c 'from scripts.verify_pdf_cjk import normalize; assert normalize("⻉") == "贝"')
)
```

## 来源与分发边界

- 公司研究、行业研究、估值与商品期货保留方木、Hermes Agent 的署名与 MIT 许可。行情解析和测试沿用 hermes-curator 的 Stock Quote Endpoints 1.0.1。各项 MIT 许可文本见所在目录的 `LICENSE-MIT`。
- 行情资料中的《A股/港股公司数据收集》1.0.0 改编自 hermes-curator，沿用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。入口记录具体归属。
- 期权模块为定制摘要、计算器与测试，保留[讲义来源和勘误](../.agents/skills/investing-options/references/sources.md)。原包未声明公开许可，未将其他模块的 MIT 许可扩展到它，也未复制原讲义。
- 本项目调整了脚本临时目录、凭据读取、Python 兼容性和案例说明，行情解析回归改用合成输入。排除个人观察池、原机迁移日志、登录态采集脚本以及依赖预置名单或本地历史序列的旧筛选和回测工具。策略验证统一使用项目引擎。历史教学案例只用于说明方法。
