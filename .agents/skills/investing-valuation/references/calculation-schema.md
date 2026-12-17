# 原体系计算JSON契约

`scripts/valuation_model.py`读取事实输入，JSON小数以Decimal保留；比例、平均数及矩阵比较使用精确有理数，最终再输出可展示小数与卡面JSON。不能用浮点或中间Decimal舍入修补0.5/1.5等边界，也不能用epsilon把真实邻界值吸到边界。它不联网、不证明来源真伪；执行者必须先核原件。百分数点输入50表示50%，金额统一`amount_unit`和`report_currency`。

## 输入

所有source/condition/asof/period/reason等证据字段若提供必须为非空白字符串；空格/制表符不算来源。年度为整数（非布尔）；先验证全量历史年度无重复冲突，再截取近年窗口，不能先排序截窗把冲突扔掉。单年普通股股息不可为负，不能等均值抵消后再检查。

- `name`、`code`：公司中文名与精确证券标识。
- `market`：`CN/HK/US`，不自动猜；`report_currency`为报表币种；`amount_unit`必填如“百万元”。股价不按百万放大，仍为每普通股或ADS价格。
- `quote`：`price`、`market_cap`（与整体归属匹配）、`currency`、`asof`、`source`。market_cap按行情币种及同金额倍率，不是只流通一类股市值。
- `profit`：`amount`、`period`如`FY2025`、`source`；程序财年格式精确为`FY`加4位年份；`anchor_year`可显式指定最近完整财年，必须int非bool，非FY窗口应写明为什么选此锚年。默认原法采用完整年度，实际TTM/预测不可悄悄替换。
- `fx`：跨币种必填`quote_to_report`、`asof`、`source`；定义是1行情币种对应报表币种金额，市值乘这个系数。同币种不填。
- `rf`：`pct`、`asof`、`source`，来源应同时指明期限/币种。pct=null表示未取得，程序不默用门槛最低档。
- `payout`：有效`committed_pct`有值时必须`source`、可核适用财年`period`，并覆盖锚年。`period`只识别`FY2025`或`FY2025-FY2027`（连接符也可为–/—）；“ongoing”等模糊词不当有效期。过期或未来才生效的承诺不能优先，可回核实历史并明确警告。无有效承诺时用`years`，最近连续3年每行`year/dividends/profit/source`。dividends是归属该财年普通股股息，不含回购或少数股东/利息；逐年比例算术均值不是合计相除。
- `tax`：`pct/condition/source`。pct=null税后待核实；已知税率必须条件和出处齐备。美国预扣不是所有居民地最终税负，不能静默混成最终到手。
- `buybacks`：`years`最近连续3年每行`year/amount/source`，仅已确认注销型支出。无披露保持未知；可用`assumed_zero: true`及`reason`明示原保守零假设，不可伪装实际0。
- `cash_base`与`cash_years`二选一，也可均不填（只粗算）：
  - `cash_base`是已完成的原现金重建结果，需`amount/basis/period/source/reconciled:true`（口径须为实收实付重建，见 cash_years 说明）。basis只可`reconstructed_2y_mean/reconstructed_all_mean/reconstructed_excl_mean/reconciled_original_bridge`；来源须可打开完整现金桥，不只是“CFO−Capex”。period必须显式`FY起年-FY止年`并截至锚年，默认2年恰为锚年−1至锚年；all/excl/等价桥还需非空白`reason`，卡面保留变体名称与理由。
  - `cash_years`逐年按**实收实付**口径重建（2026-10 会计一致性修订：不再使用“收入−应收＋预收保守”等未处理税额/存货/非现金的账载近似；收款须为实际收款或经完整调节的收款值，支出用实际付款）：各行必填`year/receipt_cash/tax_refunds/asset_disposals/investment_income/nonrecurring_in_base/supplier_cash/employee_cash/cash_taxes/cash_interest/cash_operating_expenses/capex_cash/acquisitions_cash/other_necessary_cash/delta_advances/source/reconciled:true`。
  - 字段口径：`receipt_cash`＝销售与劳务实际收到的现金（含税；直接取现金流量表科目，或经完整调节并在source说明）；`tax_refunds`＝收到的税费返还；`investment_income`＝投资性现金收益合计（联营分红/理财收益/现金利息等，分项于source列明）；`cash_operating_expenses`＝销售/管理费用等经营付现（“支付其他与经营活动有关的现金”中的费用性部分；保证金/往来款等中性项不计入，于勾稽桥列示）；`delta_advances`＝预收/合同负债净变动（增加为正），**净增额按原“预收净增加→不加回”的转译规则单列剔除**（负数不调整）。政府补助等非经常流入不计入（原V2处理）；`nonrecurring_in_base`仅限已计入收款基数的非经常现金；`revenue`与`delta_receivables`为可选信息字段，不再参与收款计算。收支金额为正且各项不重叠，未取得用null而非0。
  - 对账与验收：未施加保守调整的物理结余＋未纳项＝现金及现金等价物净增加额（容差±1千元级）；保守调整（预收剔除等）作为单独调整行，不与对账混淆；不得以“经营现金流−资本开支”直接替代结余。
  - 默认近2年现金结余平均必须截至锚年，非过去任意连续2年；`cash_base.period`也必须可核起止，不接受过期/未来基准冒充最新。不同变体用已核验cash_base显式传入，样本起止和剔除理由明确，不由程序挑好看年份。
  - AA≤0但大额回购O使原公式GG仍>0时保留算术审计；正式决策灰色并警告，`target_price/adjusted_target_price/card.v_ratio`为空，不给正常正现金买入信号。
- `quality`：`credibility`高/中/低、`payout_willingness`强/中/弱、`cyclicality`强周期/弱周期/非周期、`source`；强周期另需`cycle_position`底部/中段/顶部。
  - `traps`固定五项布尔值：`cash_deterioration/moat_erosion/industry_decline/payout_doubt/management_damage`，未核实填null或不填，不能默false。
  - `goodwill_pct`可选，原商誉上限触发数据；百分数点输入35表示35%。
  - 评级必须在底稿逐项验证，程序只按输入矩阵归类，不自行研究商业质量。

## 输出与后处理

- `rough_return_pct/precise_return_pct`等输出为百分数点小数字符串：有限小数精确保留，循环小数文本按50位有效数字展示，不用它再做判定。`exact_values`按同名字段保存无损`numerator/denominator`字符串（未知为null），精确复算/边界复核必须使用该分数。对应税前值单列；`cash_base/cash_reconstruction`保留现金过程（含物理结余、预收保守调整与调整后结余），`payout_basis/buyback_average/assumptions/warnings`保留参数和缺口。
- Python直接调用仅接受字符串、int（非bool）、Decimal、Fraction数值；已发生二进制舍入的float明确拒绝。CLI自己用`json.loads(parse_float=Decimal)`，外部调用不要先用默认json.loads生成float后再传。float仅用于最后卡面比例尺，不参与金融计算/判定。
- `hurdle_pct/gap_pct/target_price`是基础门槛与精算目标；`adjusted_hurdle_pct/adjusted_target_price`是周期修正情景；`rough_target_price`仅粗算参考。
- `decision`有label/color/trap_risk及修正后余量，缺关键资料为gray；原矩阵冲突/空档待人工裁决。
- `card`直接给渲染器；指标默认unknown，不能据“有数字/算得出”自动标为独立核验通过。人工核证后按事实/假设设置状态，但不得改核心结果使结论好看。
- 可在生成的卡面JSON加“辅助财务指标”段、同口径价格位置及来源；PE/PB/FCF不参与自动取严。当前计算器不自动抓行情，也不自动算历史价格分位、G/λ或评级，按完整方法验证后展示。
- 输出过长时拆内容，不能删关键缺口与来源；测试值、模板、synthetic/OFFLINE标记不得被当真实公司卡交付。
