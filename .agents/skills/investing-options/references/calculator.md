# 到期损益与Delta计算器

适用范围：同一标的、同一到期、同币种的普通认购/认沽及现货，标的价格S≥0。仅用Python 3标准库，按执行价切分线性区间，检查S=0、各执行价和上行无穷尾部；不是采样网格拟合。

## 输入

所有数值填写JSON数字，不填写数字字符串。quantity为带符号张数，买入正、卖出负；premium为每份标的权利金；multiplier为每张对应标的份数，必须显式提供。对已有持仓的盈亏复盘，使用实际建仓权利金和现货成本；假设从现在新建仓时，使用同一时点的可执行报价，并说明这是新仓情景而非原持仓累计收益。

```json
{
  "underlying": "教学ETF",
  "expiry": "2030-06-30",
  "currency": "CNY",
  "stock_quantity": 30000,
  "stock_entry": 2.5,
  "fees": 0,
  "legs": [
    {
      "type": "call",
      "strike": 2.5,
      "premium": 0.2,
      "quantity": -20,
      "multiplier": 10000,
      "delta": 0.4
    }
  ]
}
```

顶层必填：underlying、expiry、currency（非空字符串）、legs（数组）。stock_quantity与fees默认0；存在非零现货时须显式填写stock_entry，否则无法计算净损益。无现货时该价格可省略。fees是整个组合的成本总额，只扣一次；不含输入未提供的任何额外费用。

每条腿必填type、strike、premium、quantity、multiplier。可选delta是当前每份期权多头的Delta，尚未乘数量或反转空头符号：call在[0,1]，put在[-1,0]。空头仍填写多头Delta，脚本通过负quantity计算方向。

每条腿还可显式提供underlying、expiry、currency，但必须与顶层相同；不提供即继承顶层。调用者应先核实原始合约匹配，不能删除不同到期信息来绕过检查。脚本拒绝未知字段、负执行价或权利金、非正合约单位、非有限数字、重复JSON字段及不匹配的腿。允许教学用小数张，实盘整张、整手及卖空约束需另行核实。

## 命令

```sh
python3 '<技能根目录>/scripts/option_position.py' --input '<任务目录>/position.json' --output '<任务目录>/result.json'
```

省略--output时输出到标准输出。输入/输出路径不可相同；输出目录应事先存在。输入错误退出码为2，并向标准错误输出JSON原因。

## 输出

|字段|解释|
|---|---|
|net_initial_outlay|期权权利金＋现货成本＋fees的净支出；负值表示净收入|
|scenarios|S=0及每个执行价处的组合总净损益|
|segments|每段的from、to、slope、intercept，净损益=slope×S+intercept；to=null表示正无穷|
|max_profit / max_loss|是否unbounded；有界时amount为非负金额|
|net_pnl_bounds|带符号的最小和最大净损益；始终亏损时最大净损益仍为负，不应把max_profit=0误读为能达到零收益|
|break_even|points为孤立盈亏平衡价；intervals为整个区间均恰好零损益|
|delta|option_total、current_portfolio_total、target_stock_quantity、stock_trade_quantity，单位均为等效标的份数|

有限数值均为精确字符串，能写成有限小数时用十进制，否则为约分分数（如“1/3”）。输出不使用Infinity或NaN。无上限的amount用null，结合unbounded判断；缺Delta的汇总也用null，结合status及missing_leg_numbers判断。不要把null解释为0。

任何非零权重期权腿缺Delta，完整组合Delta与调仓结果不可确定，脚本不会擅自补零。零权重腿的未知Delta不影响总和。上述示例期权Delta=-80000、现有组合=-50000，目标持有80000份现货，本次买入50000份。

## 限制

- 所有腿按共同到期支付分析，不用于日历、跨标的、障碍/数字/路径依赖产品或负价格标的。
- 不模拟提前行权、资金利息、分红、融资融券、追加保证金或强平。脚本的损失上限是到期现金流边界，不是账户资金需求上限。
- Delta由用户或已核实模型提供，脚本不生成B-S价格、隐含波动率或Greeks。
- 非执行价的指定情景可用对应segment的线性公式复算；图形只是展示，极值与无上限判断以解析结果为准。
