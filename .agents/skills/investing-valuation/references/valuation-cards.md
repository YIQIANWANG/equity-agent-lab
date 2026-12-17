# 综合估值与卡片

所有命令从模块真实根目录运行。使用已检查依赖的 Python 3.12+，`WORK` 为本次任务目录，`TMPDIR` 指向临时工作区，`CHROME_BIN` 须显式指向经授权的 Chromium 可执行文件，未配置时仅运行计算。先准备同一锚定日的事实包，再检查，最后计算并装配。无渲染环境时仍可交付已核实的数字和待验项目，不宣称出图成功。

## 唯一事实包

按[估值政策](valuation-policy.md)和[A 股事实包说明](facts-pack-a-share.md)逐字段核验。价格、交易腿、汇率、总股本、净现金、少数权益与 WACC 从同一来源快照派生。附财务期间、数据发布日期及页码。税盾与正常化税率单独取证，β 与指数、窗口在模型间保持一致。市值、金额单位和币种要能与价格、股本相互验算。

双重上市按约定交易腿价格乘总股本，不能混用分腿市值之和。行情与报表币种不同时，按同一时点的汇率和方向先转为报表币种；展示时标清交易币种与折算口径。核对交易性金融资产、受限资金、债务、租赁以及联营投资。港股间接法的现金重建要求与双轴展示见[港股复算记录](hk-market-baseline.md)。有直接法明细时优先建立逐年现金桥。

## 判定与运行

```sh
python3 -B scripts/precheck.py --facts "$WORK/facts.json" --json
```

核对四个条件。P1 为已核现金结余非正，若只有逐年桥需待计算结果复核。P2 为两模型各自 WACC−g 中较小者低于 2 个百分点。P3 为基期 FCFF 非正。P4 为净债务超过整体市值。高杠杆和异常折价另作人工复核，见[适用性说明](high-leverage-discount-applicability.md)。

| 结果 | 接下来做什么 |
|---|---|
| `full` | 数据通过后运行完整卡 |
| `conditional` | 单项预警，注明触发条件与影响，再决定如何展示 |
| `penetration_only`，预检退出 3 | P1、P3、任一 WACC≤g，或 P2 与 P4 同时命中。停止完整卡，转入穿透速览 |
| 其他错误或缺字段 | 回到原始证据修复输入，不把程序错误当成判定 |

```sh
python3 -B scripts/run_deep_card.py --facts "$WORK/facts.json" --outdir "$WORK/base" --png "$WORK/base/card.png"
```

输入文件放在输出目录外，避免覆盖或同文件复制。编排器会再做预检，调用 `build_inputs.py` 建立三份输入和一致性核验结果，用本模块 `scripts/` 下的三个独立引擎计算，通过 `merge_card.py` 装配并由 `deep_card.py` 渲染。跨模型计算见[模型选择](model-selection.md)。不为凑齐组合而改动参数。如果穿透层不能形成门槛价，或缺少实证，停止完整卡并说明问题。

<a id="quick"></a>
## 穿透速览

仅展示穿透部分。用穿透引擎的已核结果填入独立的扁平 JSON，保留公司、日期、价格、币种、降级依据和局限。必填 `name code date price price_unit mktcap amount_unit verdict footer`，`basics` 恰好四项，`core` 三至六行。每项有 `label`、`value`，可选 `note` 或 `tone`。可另列 `quality`、`why`、`why_title`。无法形成正门槛价时如实说明，不填虚构值。

```sh
python3 -B scripts/quick_card.py --data "$WORK/quick-input.json" --out "$WORK/quick.png" --scale 2
```

## 对账与验收

- 对比 EPV 与零年 DCF，分开解释归一化盈利、季节性营运资本、联营收益、现金流和增长假设。只有增长率相同才使用相同增长率的简化推导。详见[差额分解](epv-dcf-gap-decomposition.md)及[复核实例](reconciliation-examples.md)。
- 情景只改目标参数，另存事实包和输出。对比前后输入、引擎结果与受影响字段，核对基准事实包、卡片 JSON 和 PNG 的散列值未改变。若引擎变动，按[渲染器记录](renderer-fork.md)及[基准样本](catl-2026-baseline.md)区分版本与参数差异。
- 卡片沿用[卡面规范](card-layout.md)，只展示结果和必要口径。核对正常化窗口与实际显性期、币种、终值占比、目标轴与场景带、五轴正向雷达、指标数、页尾和溢出。终值占比超过 80% 时在说明中提示。不要为排版修改数字。查看实际 PNG，不把审计 JSON 当成视觉验收。
- 保存 `facts.json`、`precheck.json`、`inputs/`、`outputs/`、`audit.json`、`engine-hashes.json` 与成品。重跑指定模型时逐一核对未舍入结果。税费、分配与市场情景不代表保证收益。
