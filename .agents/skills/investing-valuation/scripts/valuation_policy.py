"""估值输入的共同边界；来源非空检查不替代原始资料核验。"""
import math


def evidence(data, key):
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{key} 必须提供可定位来源或假设依据')
    return value.strip()


def number(data, key):
    value = data.get(key)
    if isinstance(value, bool) or value is None:
        raise ValueError(f'{key} 必须显式提供有限数值')
    try:
        value = float(value)
    except (ValueError, TypeError) as exc:
        raise ValueError(f'{key} 必须显式提供有限数值') from exc
    if not math.isfinite(value):
        raise ValueError(f'{key} 必须显式提供有限数值')
    return value


def non_financial(data):
    if data.get('company_type') != 'non_financial':
        raise ValueError('本引擎仅适用明确标记 company_type=non_financial 的非金融企业；银行、保险等须采用专用模型')


def capital_cost(data, cost, *, mode):
    non_financial(data)
    currency = evidence(data, 'cashflow_currency').upper()
    # 只检查实际计算路径会使用的字段；多余的 wacc/ke 不能绕过分项币种校验。
    direct_key = {'components': None, 'enterprise': 'wacc', 'equity': 'ke'}[mode]
    direct = direct_key if direct_key and cost.get(direct_key) is not None else None
    if direct:
        if evidence(cost, 'currency').upper() != currency:
            raise ValueError('直接资本成本与现金流币种不一致')
        evidence(cost, 'source')
        if number(cost, direct) <= -1:
            raise ValueError(f'{direct} 必须大于 -100%')
        return
    if evidence(cost, 'rf_currency').upper() != currency:
        raise ValueError('无风险利率与现金流币种不一致；先统一计价币种')
    for key in ('rf_source', 'erp_source'):
        evidence(cost, key)
    for key in ('rf', 'erp', 'beta'):
        number(cost, key)
    if cost.get('kd_pretax') is not None:
        number(cost, 'kd_pretax')
        tax_rate(cost, 'tax', 'tax_source')


def tax_rate(data, key='tax_rate', source='tax_source'):
    value = number(data, key)
    if not 0 <= value <= 1:
        raise ValueError(f'{key} 应为 0–1 的可持续税率；异常有效税率需先核实正常化')
    evidence(data, source)
    return value


def growth(data, default=None):
    value = default if data.get('g') is None else number(data, 'g')
    if value is None:
        raise ValueError('g 必须显式提供并说明长期增长依据')
    if not -1 < value < 1:
        raise ValueError('g 必须在 -100% 与 100% 之间')
    if value != 0 or default is None:
        evidence(data, 'g_source')
    return value
