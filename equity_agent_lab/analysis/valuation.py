"""Reproducible CNY valuation from explicitly supplied facts and assumptions."""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal, DecimalException, localcontext

from ..backtest.data import fingerprint

_COMMON = {"model", "currency", "period", "sources", "terminal_growth_pct", "sensitivity_pp"}
_DCF = {"fcff_ttm", "net_debt", "minority_interest", "shares", "years", "growth_pct", "wacc_pct"}
_DDM = {"dividend_per_share", "sustainable", "ke_pct"}


def _day(text) -> date:
    try:
        day = date.fromisoformat(text)
        if day.isoformat() != text:
            raise ValueError
        return day
    except (ValueError, TypeError):
        raise ValueError("估值日期需为有效的 YYYY-MM-DD") from None


def _sources(records, period: date, cutoff: date) -> dict:
    if not isinstance(records, dict) or set(records) != {"facts", "discount", "growth"}:
        raise ValueError("估值需分别提供事实、折现率和增长假设的依据")
    result = {}
    for name, record in records.items():
        if not isinstance(record, dict) or set(record) != {"date", "locator"}:
            raise ValueError(f"{name} 依据须包含日期和定位")
        day, locator = _day(record["date"]), record["locator"]
        if day >= cutoff or (name == "facts" and day < period):
            raise ValueError(f"{name} 依据须早于研究日，事实披露不能早于报告期末")
        if not isinstance(locator, str) or not 1 <= len(locator.strip()) <= 256 or not locator.isprintable():
            raise ValueError(f"{name} 依据须提供简短的原件或假设依据定位")
        result[name] = {"date": day.isoformat(), "locator": locator.strip()}
    return result


def _number(value, key: str) -> Decimal:
    if type(value) not in (int, float, Decimal):
        raise ValueError(f"{key} 须为数值")
    number = Decimal(str(value))
    if not number.is_finite() or (number and not -16 <= number.adjusted() <= 18):
        raise ValueError(f"{key} 非有限数或超出支持范围")
    if len(number.as_tuple().digits) > 28 or (key.endswith(("_pct", "_pp"))
                                               and Decimal(str(float(number))) != number):
        raise ValueError(f"{key} 超出支持精度")
    return number or Decimal(0)


def _scenario(label, values, discount_pct):
    rate = discount_pct / 100
    growth = values["terminal_growth_pct"] / 100
    row = {"scenario": label, "discount_pct": float(discount_pct)}
    if "fcff_ttm" in values:
        # Discount each explicit year once. The final term is already a present value.
        pv = values["fcff_ttm"]
        step = (1 + values["growth_pct"] / 100) / (1 + rate)
        explicit = Decimal(0)
        for _ in range(int(values["years"])):
            pv *= step
            explicit += pv
        terminal = pv * (1 + growth) / (rate - growth)
        enterprise = explicit + terminal
        row["terminal_share_pct"] = float(round(terminal / enterprise * 100, 6))
        price = (enterprise - values["net_debt"] - values["minority_interest"]) / values["shares"]
    else:
        price = values["dividend_per_share"] * (1 + growth) / (rate - growth)
    row["value_per_share"] = float(round(price, 6))
    return row


def value_company(spec: dict, company_type: str, *, as_of: str, period: str) -> dict:
    """Vary only the discount rate. Financial inputs never leave the model as raw values."""
    if company_type not in ("financial", "non_financial"):
        raise ValueError("估值需要明确企业类型")
    if not isinstance(spec, dict) or spec.get("model") not in ("dcf", "ddm"):
        raise ValueError("估值模型须为 dcf 或 ddm")
    model = spec["model"]
    dcf = model == "dcf"
    if set(spec) != _COMMON | (_DCF if dcf else _DDM):
        raise ValueError("估值输入字段缺失或与模型不符")
    if spec["currency"] != "CNY" or spec["period"] != period:
        raise ValueError("仅支持同一报告期的人民币现金流和折现率")
    end, cutoff = _day(period), _day(as_of)
    if end >= cutoff or (end.month, end.day) not in {(3, 31), (6, 30), (9, 30), (12, 31)}:
        raise ValueError("估值报告期须为研究日之前的自然季末")
    sources = _sources(spec["sources"], end, cutoff)
    values = {k: _number(spec[k], k) for k in sorted(set(spec) - {"model", "currency", "period",
                                                                  "sources", "sustainable"})}
    assumptions = {"company_type": company_type, "period": period, "as_of": as_of, "currency": "CNY"}
    assumptions.update({k: float(v) for k, v in values.items() if k.endswith(("_pct", "_pp"))})
    if dcf:
        if company_type != "non_financial" or values["fcff_ttm"] <= 0:
            raise ValueError("两阶段 DCF 仅适用于基期 TTM FCFF 为正的非金融企业")
        if type(spec["years"]) is not int or not 1 <= spec["years"] <= 100:
            raise ValueError("显性期须为 1 至 100 年的整数")
        if values["shares"] <= 0 or values["shares"] != int(values["shares"]) or values["minority_interest"] < 0:
            raise ValueError("总股数须为正整数，少数股东权益须非负")
        if values["growth_pct"] <= -100:
            raise ValueError("显性期增长率须大于 -100%")
        assumptions["years"] = spec["years"]
        limitation = "显性期按固定增速外推 TTM FCFF，终值对折现率与永续增长率之差敏感。"
        invalid = ["资本开支或营运资金变化使基期现金流不再可持续", "净债务、少数权益或股本发生重大变化"]
    else:
        if spec["sustainable"] is not True or values["dividend_per_share"] <= 0:
            raise ValueError("DDM 需要明确可持续的正年度每股股利")
        assumptions["sustainable"] = True
        limitation = "以年度每股股利为基期，假设长期稳定增长，未包括回购。"
        invalid = ["每股股利含不可持续的特别分红", "派息政策、盈利或监管资本约束发生重大变化"]

    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 48, ROUND_HALF_UP
        rate = values["wacc_pct" if dcf else "ke_pct"]
        shift, growth = values["sensitivity_pp"], values["terminal_growth_pct"]
        if shift <= 0 or growth <= -100 or rate - shift <= max(0, growth):
            raise ValueError("敏感性步长须为正，永续增速须大于 -100%，各档折现率须为正且高于永续增速")
        try:
            scenarios = [_scenario(label, values, discount) for label, discount in (
                ("low", rate + shift), ("base", rate), ("high", rate - shift)
            )]
        except DecimalException:
            raise ValueError("估值结果超出支持的数值范围") from None
        normalized = {key: str(value.normalize()) for key, value in values.items()}
    return {
        "model": model, "sources": sources, "assumptions": assumptions, "scenarios": scenarios,
        "input_sha256": fingerprint(["valuation-v1", model, sources, assumptions, normalized]),
        "limitations": [limitation, "模型演算，非预测，不构成投资建议。参数与来源真实性须另行核实。"],
        "invalidation_conditions": invalid + ["资本成本或长期增长假设失去证据支持"],
    }
