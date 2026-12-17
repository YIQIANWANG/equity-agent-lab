# 三种计算口径

命令从 `investing-valuation` 实体根目录执行。`WORK` 指向此次任务的独立目录。输入必须来自本次核实的事实或明确标注的情景，数值和来源要求见[共同政策](valuation-policy.md)。只问参数时直接解释其依据、单位、计算和敏感性，不强制渲染。

<a id="dcf"></a>
## 现金流折现

1. 确认本期三表、财务费用附注、股本、价格与非经营资产。优先以 TTM 构造基期，按“上年全年 − 上年同期累计 + 本期累计”滚动。核对利息收支分类和资本开支，避免重复加减。用本模型口径核对 FCFF = 经营现金流 + 利息费用×(1−税率) − 利息收入×(1−税率) − 资本开支。季节性强时不把半年度简单翻倍。
2. 用与现金流同币种的 Rf，记录 ERP、指数、β 的窗口与频率、税前债务成本及税盾税率和权重。Ke = Rf + β×ERP，WACC = Ke×权益权重 + 税后债务成本×债务权重。核对权重和、计价日期和单位。[ERP 校准](erp-calibration.md)仅作方法参考。回归可使用 `scripts/beta_regression.py` 的 `--stock`、`--index` 和 `--out`，对齐交易日、收益定义与样本窗口。
3. 解释 `g_start`、`years` 和 `g` 的依据及增长收敛路径，显性期与 β 窗口分开论证。折现显性现金流及终值，核验 WACC−g、终值占比、净现金、少数权益、总股本与每股单位。报告 WACC×g、各显性期、市场隐含假设与直接永续结果。显性期为零时基于未正常化现金流的对照，不能当成标准 EPV。

```sh
python3 -B scripts/dcf_standard.py --data "$WORK/dcf.json" --out "$WORK/dcf-result.json"
```

使用[宁德案例](catl-2026-case.md)、[百胜案例](yumc-2026-case.md)及[讲解笔记](teaching-notes.md)时保留历史锚点。参数越界时说明原因，不擅自替换用户指定的数值。

<a id="epv"></a>
## 盈利能力价值

完整研究取 5–10 个年报，至少覆盖 5 年。周期不足时注明局限。按[正常化口径](methodology.md)保留各年法定值、调整项、理由与出处。

1. 跨周期估计利润率并结合当前收入，或用适合成熟业务的平均盈利作为基准，说明选择。
2. 逐项分析减值、处置、补助、重组等是否重复出现。已在历史 EBIT 调整过的内容不可再加回。
3. 用可持续税率税后化，列示优惠、递延税和历史有效税率的影响。与债务税盾税率分别核验。
4. 加回折旧摊销。
5. 扣除有证据支持的维护性开支。只能以折旧近似时标为假设，并列总资本开支。得到可持续盈利 C。

```sh
python3 -B scripts/epv_standard.py --data "$WORK/epv.json" --out "$WORK/epv-result.json"
```

企业口径默认 C/WACC，非零增长情景按 C×(1+g)/(WACC−g) 复算。由企业价值加净现金、扣少数权益、除总股本。仅需股东口径对照时显式传 `--caliber equity`，核对股权现金流与 Ke，避免重复扣少数股东。解释价差时拆解正常化、营运资本、再投资、资本成本和增长率。不要假定 EPV 一定低于 DCF。[历史对拍](catl-2026-epv-run.md)的参数只服务当次复算。

<a id="shareholder"></a>
## 股东穿透回报

先按[会计与数据](accounting-and-data.md)确认主体、普通股归属、财年和最新中期。对照[十一项精算步骤](methodology-11steps.md)、[输入契约](calculation-schema.md)和[共用门槛](shared-tables.md)判断能否精算。讲解概念时可读[术语说明](concept-explainer.md)。

- 先区分法定归母利润和调整后可归属数。粗算使用净利，精算使用重建现金结余。不能把粗算改名为精算。检查税额、预收、其他收支、非经常项目和再投资扣除，CFO 仅做勾稽。资本开支、并购与必要义务逐笔去重。详见[现金重建](cash-reconstruction-notes.md)。
- 精算交付 `cash_years` 的逐年桥，或有期间、选择理由和核验依据的 `cash_base`。核对近两年调整后结余均值、上划限制、集团与母公司差异。缺直接法明细时，只用与原方法等价且已勾稽的桥。现金结余非正时不能强造正门槛价。
- M 为有效普通股股息支付承诺，或按[锚定规则](judgment-anchors.md)取近三个财年股息支付率的算术均值。O 使用可核销毁型回购的三年年均额，不能变成已到账股息或重复计入 M。Q 按[税收假设](tax-assumptions.md)注明持有人、市场与适用条件。未知数和明示的保守零假设分开。
- 使用引擎的 Decimal 与有理数比较门槛，判档前不舍入。复算粗精差异、收入敏感性与分配可信度。支付率低时两结果接近不证明现金重建正确。案例可对照[腾讯示例](tencent-example.md)和[原方法记录](original-system.md)。

```sh
python3 -B scripts/valuation_model.py --data "$WORK/pen.json" --out "$WORK/pen-calc.json" --card-out "$WORK/pen-card.json"
```

此处的 `pen-card.json` 是计算器自身的卡片结构。速览版要按[速览字段](valuation-cards.md#quick)单独装配，不能把两种卡面 JSON 混用。独立 DCF、EPV 可加 `--selftest` 做算法回归，不能代替真值核验。
