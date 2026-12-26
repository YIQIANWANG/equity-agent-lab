#!/usr/bin/env python3
"""Original-framework arithmetic, kept separate from the PNG renderer.

Amounts share report currency and unit. Percentage inputs are points (50=50%).
No network data, inferred tax rate, or implicit FCF-to-AA substitution.
"""
import argparse
import json
import re
import sys
from decimal import Context, Decimal, InvalidOperation, localcontext
from fractions import Fraction
from pathlib import Path

HUNDRED = Fraction(100)


class ValuationSchemaError(ValueError):
    """A source figure or record cannot represent the required exact input."""


def number(value, name):
    if isinstance(value, float):
        raise ValuationSchemaError(f'{name} 不接受已舍入的float；请传字符串、Decimal或整数；JSON须用parse_float=Decimal')
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal, Fraction)):
        raise ValuationSchemaError(f'{name} 需要明确有限数值')
    if isinstance(value, Fraction):
        return value
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f'{name} 需要明确有限数值') from exc
    if not result.is_finite():
        raise ValueError(f'{name} 需要明确有限数值')
    return Fraction(result)


def text(value):
    """Preserve terminating values exactly; recurring text has a rational audit."""
    if value is None:
        return None
    value = Fraction(value)
    denominator = value.denominator
    twos = fives = 0
    while denominator % 2 == 0:
        denominator //= 2
        twos += 1
    while denominator % 5 == 0:
        denominator //= 5
        fives += 1
    if denominator == 1:
        places = max(twos, fives)
        if not places:
            return str(value.numerator)
        scaled = abs(value.numerator) * 2 ** (places - twos) * 5 ** (places - fives)
        digits = str(scaled).zfill(places + 1)
        return ('-' if value < 0 else '') + digits[:-places] + '.' + digits[-places:]
    # Rendering only: no arithmetic, eligibility, or comparisons use this value.
    with localcontext(Context(prec=50)):
        return format(Decimal(value.numerator) / Decimal(value.denominator), 'f')


def shown(value, suffix=''):
    if value is None:
        return '未取得'
    value = Fraction(value)
    cents, remainder = divmod(abs(value.numerator) * 100, value.denominator)
    if remainder * 2 > value.denominator or (remainder * 2 == value.denominator and cents % 2):
        cents += 1
    return f'{"-" if value < 0 else ""}{cents // 100}.{cents % 100:02d}{suffix}'


def evidence(record, fields, name, required=False):
    """Missing optional evidence stays unknown; supplied evidence must be text."""
    if not isinstance(record, dict):
        raise ValuationSchemaError(f'{name} 必须为记录对象')
    for field in fields:
        if field not in record and not required:
            continue
        value = record.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f'{name}.{field} 必须为非空白字符串，不以默认值补齐证据')


def annual_records(rows, name):
    """Validate the full input set before sorting or selecting any window."""
    if not isinstance(rows, list):
        raise ValuationSchemaError(f'{name} 必须为逐年记录数组')
    seen = set()
    for row in rows:
        year = row.get('year') if isinstance(row, dict) else None
        if not isinstance(year, int) or isinstance(year, bool):
            raise ValuationSchemaError(f'{name}.year 必须为整数财年，不能为布尔值或隐式转换')
        if year in seen:
            raise ValueError(f'{name} 年度重复：{year}')
        seen.add(year)
        evidence(row, ('source',), name, required=name in {'payout.years', 'buybacks.years'})
    return sorted(rows, key=lambda row: row['year'])


def fiscal_anchor(data):
    """An explicit non-FY anchor must be an integer, never an inferred year."""
    explicit = data.get('anchor_year')
    if explicit is not None and (not isinstance(explicit, int) or isinstance(explicit, bool)):
        raise ValueError('anchor_year 必须为整数财年，不能为布尔值或隐式转换')
    match = re.fullmatch(r'FY([0-9]{4})', data.get('profit', {}).get('period', ''))
    return int(match[1]) if match else explicit


def fiscal_range(period, allow_single=True):
    """Recognize stated FY endpoints only; an opaque label is not evidence."""
    if not isinstance(period, str):
        return None
    match = re.fullmatch(r'FY([0-9]{4})(?:\s*[-–—]\s*FY([0-9]{4}))?', period)
    if not match or (not allow_single and match[2] is None):
        return None
    first, last = int(match[1]), int(match[2] or match[1])
    return (first, last) if first <= last else None


def cash_reconstruction(data, warnings, anchor_year=None):
    """Steps 3–8 in actual-receipts/actual-payments terms (2026-10 accounting-consistency revision); never silently replace with CFO/FCF."""
    if data.get('cash_base') is not None and data.get('cash_years'):
        raise ValueError('cash_base 与 cash_years 不能同时指定')
    supplied = data.get('cash_base', {})
    valid_basis = {'reconstructed_2y_mean', 'reconstructed_all_mean',
                   'reconstructed_excl_mean', 'reconciled_original_bridge'}
    if supplied:
        if (supplied.get('basis') in valid_basis and supplied.get('reconciled') is True
                and supplied.get('source') and supplied.get('period')
                and supplied.get('amount') is not None):
            anchor_year = fiscal_anchor(data) if anchor_year is None else anchor_year
            period = fiscal_range(supplied['period'], allow_single=False)
            if period is None or anchor_year is None or period[1] != anchor_year:
                warnings.append('现金基准期间无法核对至利润完整财年锚年；过期/未来/未知期间不作本期精算')
                return None, supplied['period'] + '（锚年待核）', [], supplied['source']
            if supplied['basis'] == 'reconstructed_2y_mean':
                if period != (anchor_year - 1, anchor_year):
                    warnings.append('默认现金基准须为截至利润锚年的连续近2个完整年度')
                    return None, supplied['period'] + '（非近2年）', [], supplied['source']
            elif not isinstance(supplied.get('reason'), str) or not supplied['reason'].strip():
                warnings.append('全期/剔除/等价现金桥变体须明确起止期间及选择理由，不冒充默认近2年均值')
                return None, supplied['period'] + '（变体理由待补）', [], supplied['source']
            return number(supplied['amount'], 'cash_base'), supplied['period'], [], supplied['source']
        warnings.append('现金基准未证明与原步骤3–8一致，不以CFO或FCF替代精算结余')
        return None, '待补原体系收支重建', [], ''
    rows = annual_records(data.get('cash_years', []), 'cash_years')

    ledger, residuals = [], []
    for row in rows:
        if row.get('reconciled') is not True or not row.get('source'):
            warnings.append(f'{row["year"]}现金收支未完成同口径和去重核验')
            return None, '待补核验', ledger, ''
        if row.get('receipt_cash') is None:
            warnings.append(f'{row["year"]}未提供实际收款（receipt_cash）；账载近似不成立（未处理税额/存货/非现金），须补实际收款或经完整调节的收款值')
            return None, '收款未按实际收款口径重建', ledger, ''
        keys = ('receipt_cash', 'tax_refunds', 'asset_disposals', 'investment_income',
                'nonrecurring_in_base', 'supplier_cash', 'employee_cash', 'cash_taxes',
                'cash_interest', 'cash_operating_expenses', 'capex_cash',
                'acquisitions_cash', 'other_necessary_cash', 'delta_advances')
        if any(row.get(key) is None for key in keys):
            warnings.append(f'{row["year"]}现金重建缺少必要原始金额，未取得不当作0')
            return None, '现金重建缺项', ledger, ''
        values = {key: number(row[key], key) for key in keys}
        for key in keys:
            if key != 'delta_advances' and values[key] < 0:
                raise ValueError(f'{key} 按正收支金额输入；冲回/退税须先拆出并说明')
        receipts = values['receipt_cash']
        expenses = sum(values[key] for key in ('supplier_cash', 'employee_cash',
                                               'cash_taxes', 'cash_interest',
                                               'cash_operating_expenses'))
        reinvestment = sum(values[key] for key in ('capex_cash', 'acquisitions_cash',
                                                   'other_necessary_cash'))
        residual = (receipts + values['tax_refunds'] + values['asset_disposals']
                    + values['investment_income']
                    - values['nonrecurring_in_base'] - expenses - reinvestment)
        advance_adjustment = max(values['delta_advances'], Fraction('0'))
        adjusted = residual - advance_adjustment
        residuals.append(adjusted)
        ledger.append({'year': row['year'], 'receipts': text(receipts),
                       'operating_expenses': text(expenses), 'reinvestment': text(reinvestment),
                       'cash_residual': text(residual),
                       'advance_conservatism': text(-advance_adjustment),
                       'adjusted_residual': text(adjusted), 'source': row['source']})
    if len(ledger) < 2 or ledger[-1]['year']-ledger[-2]['year'] != 1:
        warnings.append('精算现金结余不足连续2个完整年度；仅保留粗算')
        return None, '未取得连续两年基准', ledger, ''
    anchor_year = fiscal_anchor(data) if anchor_year is None else anchor_year
    if anchor_year is None or (ledger[-2]['year'], ledger[-1]['year']) != (anchor_year - 1, anchor_year):
        warnings.append('现金收支重建未覆盖截至利润锚年的近2个完整年度；过期/未来年度仅保留底稿')
        return None, '现金年度与利润财年锚点不符', ledger, ''
    base = sum(residuals[-2:]) / 2
    return base, f'FY{ledger[-2]["year"]}–FY{ledger[-1]["year"]}近2年均值', ledger, '；'.join(row['source'] for row in ledger[-2:])


def cycle_hurdle(hurdle, quality):
    if hurdle is None or quality.get('cyclicality') != '强周期':
        return hurdle
    adjustments = {'底部': Fraction(-1), '中段': Fraction(0), '顶部': Fraction(2)}
    position = quality.get('cycle_position')
    return hurdle + adjustments[position] if position in adjustments else None


def judgment(precise, hurdle, quality):
    """Use the original margin/credibility/trap matrix, not yield color bands."""
    precise = None if precise is None else number(precise, 'precise return')
    hurdle = None if hurdle is None else number(hurdle, 'hurdle')
    result = {'label': '待补资料，暂不判定', 'color': 'gray',
              'trap_risk': '未知', 'adjusted_hurdle_pct': text(hurdle),
              'adjusted_gap_pct': None}
    traps = quality.get('traps', {})
    keys = ('cash_deterioration', 'moat_erosion', 'industry_decline',
            'payout_doubt', 'management_damage')
    complete = all(isinstance(traps.get(key), bool) for key in keys)
    if quality.get('payout_willingness') == '弱' and traps.get('payout_doubt') is False:
        raise ValueError('分配意愿弱却把分配意愿陷阱填为不存在，须先核清')
    if complete:
        count = sum(traps[key] for key in keys)
        result.update(trap_count=count, trap_risk='低' if count == 0 else '中' if count == 1 else '高')
    cycle = quality.get('cyclicality')
    adjusted = cycle_hurdle(hurdle, quality)
    cycle_known = cycle in {'强周期', '弱周期', '非周期'}
    if cycle == '强周期':
        position = quality.get('cycle_position')
        cycle_known = position in {'底部', '中段', '顶部'}

    result['adjusted_hurdle_pct'] = text(adjusted)
    if precise is None or hurdle is None or adjusted is None:
        return result
    gap = precise - adjusted
    result['adjusted_gap_pct'] = text(gap)
    credibility = quality.get('credibility')
    if (not complete or credibility not in {'高', '中', '低'} or not cycle_known
            or quality.get('payout_willingness') not in {'强', '中', '弱'} or not quality.get('source')):
        return result
    risk = result['trap_risk']
    if risk == '高' and precise < hurdle * Fraction('1.5'):
        label, color = '排除', 'red'
    elif gap < 0:
        label, color = '不建仓', 'red'
    elif credibility == '低':
        label, color = '观察或不建仓', 'yellow'
    elif gap == Fraction('0.5'):
        label, color = '原矩阵0.5百分点边界重叠，待人工裁决', 'gray'
    elif gap >= Fraction('1.5') and credibility == '高' and risk == '低':
        label, color = '标准仓位', 'green'
    elif gap >= Fraction('1.5') and ((credibility == '高' and risk == '中') or
                                    (credibility == '中' and risk == '低')):
        label, color = '70%', 'yellow'
    elif Fraction('0.5') <= gap < Fraction('1.5') and credibility == '高' and risk == '低':
        label, color = '50%', 'yellow'
    elif Fraction('0.5') <= gap < Fraction('1.5') and credibility == '中' and risk == '低':
        label, color = '观察（30%）', 'yellow'
    elif 0 <= gap < Fraction('0.5'):
        label, color = '观察或等待', 'yellow'
    else:
        label, color = '原矩阵未覆盖，待人工裁决', 'gray'
    if quality.get('goodwill_pct') is not None:
        goodwill = number(quality['goodwill_pct'], 'goodwill_pct')
        if goodwill > Fraction('30') and label in {'标准仓位', '70%'}:
            label, color = '50%（商誉上限）', 'yellow'
    result.update(label=label, color=color)
    return result


def calculate(data):
    if not isinstance(data.get('amount_unit'), str) or not data['amount_unit'].strip():
        raise ValueError('所有金额须统一并明确 amount_unit，股价仍为每股/ADS单位')
    for section, fields in (('quote', ('source', 'asof', 'currency')),
                            ('profit', ('source', 'period')),):
        evidence(data.get(section, {}), fields, section, required=True)
    for section, fields in (('cash_base', ('source', 'period', 'reason')),
                            ('payout', ('source', 'period')),
                            ('tax', ('source', 'condition')),
                            ('rf', ('source', 'asof')),
                            ('fx', ('source', 'asof')),
                            ('quality', ('source',)),
                            ('buybacks', ('reason',))):
        if data.get(section) is not None:
            evidence(data[section], fields, section)
    quote = data['quote']
    anchor_year = fiscal_anchor(data)
    price = number(quote['price'], 'price')
    cap = number(quote['market_cap'], 'market_cap')
    if cap <= 0 or price <= 0:
        raise ValueError('股价与整体市值必须大于零')
    if quote['currency'] != data['report_currency']:
        fx_data = data.get('fx', {})
        if not fx_data.get('source') or not fx_data.get('asof'):
            raise ValueError('跨币种必须提供有来源和日期的 quote_to_report 汇率')
        factor = number(fx_data.get('quote_to_report'), 'quote_to_report')
        if factor <= 0:
            raise ValueError('quote_to_report 必须大于零，含义为1行情币种对应报表币种金额')
        cap *= factor
    assumptions, warnings = [], []
    profit = number(data['profit']['amount'], 'profit')
    payout_data = data.get('payout', {})
    payout_years = annual_records(payout_data.get('years', []), 'payout.years')
    for row in payout_years:
        if number(row.get('dividends'), 'fiscal dividends') < 0:
            raise ValueError('逐年财年股息不能为负，不能以均值抵销无效年度')
    payout = None
    payout_basis = '未取得股息支付率锚定'
    if payout_data.get('committed_pct') is not None:
        if not payout_data.get('source') or not payout_data.get('period'):
            raise ValueError('承诺支付率须提供原文来源及适用期间')
        committed = number(payout_data['committed_pct'], 'committed_pct')
        if committed < 0:
            raise ValueError('股息支付率不能为负')
        commitment_period = fiscal_range(payout_data['period'])
        if (commitment_period is not None and anchor_year is not None
                and commitment_period[0] <= anchor_year <= commitment_period[1]):
            payout = committed
            payout_basis = '有效承诺股息支付率'
        else:
            warnings.append('股息支付率承诺已过期、尚未生效或适用期不可核；改核近3年财年历史，不默认有效')
    if payout is None:
        years = payout_years[-3:]
        if (len(years) == 3 and len({row['year'] for row in years}) == 3
                and years[-1]['year'] - years[0]['year'] == 2
                and anchor_year is not None and years[-1]['year'] == anchor_year):
            ratios = []
            for row in years:
                if not row.get('source'):
                    raise ValueError('逐年股息/利润须有财年归属来源')
                earnings = number(row['profit'], 'fiscal profit')
                if earnings <= 0:
                    warnings.append('历史年度利润非正，支付率均值无法正常锚定')
                    break
                ratios.append(number(row['dividends'], 'fiscal dividends') / earnings * HUNDRED)
            if len(ratios) == 3:
                payout = sum(ratios) / 3
                payout_basis = '近3年财年股息支付率算术均值'
    if payout is None:
        warnings.append('缺少有效承诺或完整连续3年财年支付率，穿透回报率待补')
    elif payout < 0:
        raise ValueError('股息支付率不能为负')
    tax_data = data.get('tax', {})
    tax = None if tax_data.get('pct') is None else number(tax_data['pct'], 'tax_pct')
    if tax is not None and (not tax_data.get('condition') or not tax_data.get('source')):
        raise ValueError('税后计算须明确税务适用条件及核对来源')
    if tax is not None and not 0 <= tax <= HUNDRED:
        raise ValueError('股息税率必须在0–100个百分点之间')
    if tax is None:
        warnings.append('股息税后条件未知；税前单列，税后收益与正式结论待核实')
    buyback_data = data.get('buybacks', {})
    buyback_years = annual_records(buyback_data.get('years', []), 'buybacks.years')
    buyback = None
    if buyback_data.get('assumed_zero') is True:
        if not buyback_data.get('reason'):
            raise ValueError('注销回购假设0须说明原因')
        buyback = Fraction('0')
        assumptions.append('年均注销型回购假设0：'+buyback_data['reason'])
    else:
        records = buyback_years[-3:]
        if (len(records) == 3 and len({row['year'] for row in records}) == 3
                and records[-1]['year']-records[0]['year'] == 2
                and anchor_year is not None and records[-1]['year'] == anchor_year):
            if any(not row.get('source') for row in records):
                raise ValueError('逐年注销回购须提供来源，不能仅以毛回购代入')
            amounts = [number(row['amount'], 'cancellation buyback') for row in records]
            if any(value < 0 for value in amounts):
                raise ValueError('注销型回购金额不能为负')
            buyback = sum(amounts) / 3
    if buyback is None:
        warnings.append('注销型回购未确认，不能自动当作实际0')
    market = data['market']
    if market not in {'CN', 'HK', 'US'}:
        raise ValueError('market 必须为 CN/HK/US，不自动猜测市场')
    rf = None if data.get('rf', {}).get('pct') is None else number(data['rf']['pct'], 'rf_pct')
    if rf is not None and (not data['rf'].get('source') or not data['rf'].get('asof')):
        raise ValueError('无风险利率须提供数据日期及来源')
    # 2026-10-17 方木拍板：中国企业（A股与港股上市的中国公司）①门槛一律 Rf+2、floor 3.5%，
    # 不再按上市地套港股 max(5%, Rf+3%)；美股暂保留原体系 max(5%, Rf_US+3%)。
    floor, spread = ((Fraction('3.5'), Fraction('2')) if market in ('CN', 'HK')
                     else (Fraction('5'), Fraction('3')))
    hurdle = None if rf is None else max(floor, rf + spread)
    base, base_period, ledger, cash_source = cash_reconstruction(data, warnings, anchor_year)
    selected_cash = data.get('cash_base') or {}
    if base is not None and selected_cash.get('basis') in {
            'reconstructed_all_mean', 'reconstructed_excl_mean', 'reconciled_original_bridge'}:
        basis_label = {'reconstructed_all_mean': '全期均值',
                       'reconstructed_excl_mean': '剔除年份均值',
                       'reconciled_original_bridge': '原收支等价现金桥'}[selected_cash['basis']]
        assumptions.append(f'现金基准显式采用{basis_label}（{base_period}）；理由：{selected_cash["reason"]}')
    advance_rows = [row for row in (ledger or [])[-2:] if row.get('advance_conservatism') not in (None, '0')]
    if advance_rows:
        assumptions.append('预收净增已按原保守规则单列剔除（' + '；'.join(
            f'FY{row["year"]}：{row["advance_conservatism"]}（{data.get("amount_unit", "")}）'
            for row in advance_rows) + '）；对账与保守调整分离')
    ready = payout is not None and buyback is not None
    rough_pre = (profit * payout / HUNDRED + buyback) / cap * HUNDRED if ready else None
    precise_pre = (base * payout / HUNDRED + buyback) / cap * HUNDRED if ready and base is not None else None
    rough = (profit * payout / HUNDRED * (1-tax/HUNDRED) + buyback) / cap * HUNDRED if ready and tax is not None else None
    precise = (base * payout / HUNDRED * (1-tax/HUNDRED) + buyback) / cap * HUNDRED if ready and tax is not None and base is not None else None
    gap = None if hurdle is None or precise is None else precise - hurdle
    positive_cash_base = base is not None and base > 0
    target = price * precise / hurdle if positive_cash_base and hurdle is not None and precise is not None and precise > 0 else None
    rough_formula = rough
    if profit <= 0:
        warnings.append('归母利润非正：原公式算术值保留底稿，不正常解释支付率粗算或自动出有利结论')
        rough = None
    rough_target = price * rough / hurdle if hurdle is not None and rough is not None and rough > 0 else None
    if precise is None and rough_target is not None:
        assumptions.append(f'粗算门槛参考价 {shown(rough_target)} {quote["currency"]}；不是精算目标价，未完成正式判定')
    quality = data.get('quality') or {}
    decision = judgment(precise if positive_cash_base else None, hurdle, quality)
    if base is not None and base <= 0:
        warnings.append('重建现金结余基准非正：原公式算术值仅保留审计；无正常正门槛价，不作正常分级')
        decision.update(label='现金结余非正，待核分配基础', color='gray')
    if profit <= 0:
        decision.update(label='利润非正，待核分配基础', color='gray')
    adjusted_hurdle = cycle_hurdle(hurdle, quality)
    adjusted_target = price * precise / adjusted_hurdle if positive_cash_base and precise is not None and precise > 0 and adjusted_hurdle is not None and adjusted_hurdle > 0 else None
    if precise is not None and precise <= 0:
        warnings.append('精算模型回报非正：无正常正门槛价；不将零价或负价画成买入信号')
    credibility_display = quality.get('credibility', '未取得') if base is not None and rough is not None and precise is not None else '待复核（粗精算未齐）'
    hurdle_rule = 'max(3.5%, Rf+2%)' if market in ('CN', 'HK') else 'max(5%, Rf_US+3%)'
    metrics = [
        {'label': '粗算穿透回报率', 'value': shown(rough, '%'), 'status': 'unknown',
         'std': '归母利润 × 股息支付率 × 条件到手比例 ＋ 年均注销回购，再除整体市值'},
        {'label': '精算穿透回报率', 'value': shown(precise, '%'), 'status': 'unknown',
         'std': '重建现金结余 × 股息支付率 × 条件到手比例 ＋ 年均注销回购，再除整体市值'},
        {'label': '股息支付率锚定', 'value': shown(payout, '%'), 'status': 'unknown',
         'std': payout_basis + '；' + payout_data.get('source', '逐年财报来源见底稿')},
        {'label': '目标回报率门槛', 'value': shown(hurdle, '%'), 'status': 'unknown',
         'std': '基础门槛 '+hurdle_rule+'；周期修正另列'},
        {'label': '可支配现金结余基准', 'value': shown(base), 'status': 'unknown',
         'std': base_period + '；金额单位 '+data.get('amount_unit', '未标明')+' '+data['report_currency']},
        {'label': '年均注销型回购', 'value': shown(buyback), 'status': 'unknown',
         'std': '最近3年；'+data['amount_unit']+' '+data['report_currency']+'；非持有人到账现金'},
    ]
    metrics.extend([
        {'label': '股息税率（条件）', 'value': shown(tax, '%'), 'status': 'unknown',
         'std': tax_data.get('condition', '税后待核实') + ('；到手比例 '+shown(HUNDRED-tax, '%') if tax is not None else '')},
        {'label': '无风险利率', 'value': shown(rf, '%'), 'status': 'unknown',
         'std': str(data.get('rf', {}).get('asof', '未知时点'))+'；'+str(data.get('rf', {}).get('source', '未取得'))},
        {'label': '价值陷阱风险', 'value': decision['trap_risk'], 'status': 'unknown',
         'std': '现金趋势、护城河、行业衰退、分配意愿、管理层共5项'},
        {'label': '外推可信度', 'value': credibility_display, 'status': 'unknown',
         'std': quality.get('source', '尚未完成五维核验')},
    ])
    if quality.get('cyclicality') == '强周期':
        metrics.extend([
            {'label': '周期修正后门槛', 'value': shown(adjusted_hurdle, '%'), 'status': 'unknown',
             'std': '强周期'+quality.get('cycle_position', '位置待核')+'；底部−1／顶部+2个百分点'},
            {'label': '周期修正参考价', 'value': '未取得' if adjusted_target is None else shown(adjusted_target)+' '+quote['currency'], 'status': 'unknown',
             'std': '按周期修正门槛换算；图尺仍展示基础门槛价，不混为一个价格'},
        ])
    if tax is None:
        metrics.extend([
            {'label': '粗算穿透回报率（税前）', 'value': shown(rough_pre, '%'), 'status': 'unknown', 'std': '不替代税后门槛比较'},
            {'label': '精算穿透回报率（税前）', 'value': shown(precise_pre, '%'), 'status': 'unknown', 'std': '税后值待核实'},
        ])
    sources = [quote['source'], data['profit']['source'], data.get('rf', {}).get('source', ''),
               payout_data.get('source', ''), tax_data.get('source', ''), cash_source,
               quality.get('source', '')]
    sources.extend(row.get('source', '') for row in payout_data.get('years', []))
    sources.extend(row.get('source', '') for row in buyback_data.get('years', []))
    if quote['currency'] != data['report_currency']:
        sources.append(data['fx']['source'])
    card = {
        'name': data['name'], 'card_title': '估值综合卡', 'code': data.get('code', ''),
        'date': str(quote.get('asof', '')) + ' ｜ ' + data['profit']['period'],
        'price': '现价 '+shown(price), 'price_unit': quote['currency'],
        'mktcap': f'整体市值 {shown(cap)} {data["amount_unit"]}（{data["report_currency"]}）',
        'sections': [{'title': '穿透现金回报', 'metrics': metrics}],
        'v_ratio': None if target is None else float(target / price * HUNDRED),
        'v_labels': [f'基础{shown(hurdle, "%")}门槛价 {shown(target)} {quote["currency"]}', f'现价 {shown(price)} {quote["currency"]}'],
        'pos_pct': None, 'verdict': decision['label'], 'verdict_color': decision['color'],
        'verdict_sub': ('精算/税后资料未齐；仅保留已取得的粗算或税前信息，尚未形成正式结论' if precise is None else
                        f'精算回报 {shown(precise, "%")}；基础门槛 {shown(hurdle, "%")}；'
                        f'修正后门槛 {shown(adjusted_hurdle, "%")}；余量 {decision["adjusted_gap_pct"] or "未知"} 个百分点；'
                        f'价值陷阱风险 {decision["trap_risk"]}；可信度 {credibility_display}；比较用未舍入值'),
        'note': '税务条件：' + tax_data.get('condition', '未知，税后待核实') + '\n' + '\n'.join(assumptions+warnings),
        'footer': '来源：' + '；'.join(dict.fromkeys(source for source in sources if source)),
    }
    numeric_values = {
        'rough_return_pct': rough, 'precise_return_pct': precise,
        'rough_formula_pct': rough_formula,
        'rough_return_pre_tax_pct': rough_pre, 'precise_return_pre_tax_pct': precise_pre,
        'market_cap_report': cap, 'cash_base': base,
        'payout_pct': payout, 'buyback_average': buyback,
        'hurdle_pct': hurdle, 'gap_pct': gap, 'target_price': target,
        'rough_target_price': rough_target, 'adjusted_hurdle_pct': adjusted_hurdle,
        'adjusted_target_price': adjusted_target,
        'adjusted_gap_pct': None if precise is None or adjusted_hurdle is None else precise - adjusted_hurdle,
    }
    exact_values = {key: None if value is None else
                    {'numerator': str(value.numerator), 'denominator': str(value.denominator)}
                    for key, value in numeric_values.items()}
    return {
        'rough_return_pct': text(rough), 'precise_return_pct': text(precise),
        'rough_formula_pct': text(rough_formula),
        'rough_return_pre_tax_pct': text(rough_pre), 'precise_return_pre_tax_pct': text(precise_pre),
        'market_cap_report': text(cap), 'cash_base': text(base),
        'cash_base_period': base_period, 'cash_reconstruction': ledger,
        'payout_pct': text(payout), 'buyback_average': text(buyback),
        'hurdle_pct': text(hurdle), 'gap_pct': text(gap), 'target_price': text(target),
        'rough_target_price': text(rough_target),
        'adjusted_hurdle_pct': text(adjusted_hurdle), 'adjusted_target_price': text(adjusted_target),
        'decision': decision, 'card': card, 'payout_basis': payout_basis,
        'assumptions': assumptions, 'warnings': warnings,
        'exact_values': exact_values,
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', required=True)
    parser.add_argument('--out', required=True, help='calculation audit JSON')
    parser.add_argument('--card-out', required=True, help='renderer input JSON')
    args = parser.parse_args()
    try:
        result = calculate(json.loads(Path(args.data).read_text(encoding='utf-8'),
                                      parse_float=Decimal, parse_constant=Decimal))
        for target, payload in ((args.out, result), (args.card_out, result['card'])):
            path = Path(target).expanduser()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    except (ValueError, KeyError, OSError, TypeError) as exc:
        print(f'估值计算失败：{exc}', file=sys.stderr)
        sys.exit(1)
    print(json.dumps({'calculation': args.out, 'card': args.card_out,
                      'rough_return_pct': result['rough_return_pct'],
                      'precise_return_pct': result['precise_return_pct'],
                      'hurdle_pct': result['hurdle_pct']}, ensure_ascii=False))
