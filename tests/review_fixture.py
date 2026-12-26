"""Synthetic replies used only in isolated HTTP and browser tests."""
import json


def review_reply(role):
    if role == "risk":
        value = {"summary": "新增客户与收入分散之间仍缺少定量证据。",
                 "conflicts": ["多头与空头对 E1 的解释不同。"], "questions": ["客户集中度的统计口径是否一致？"]}
    else:
        stance, reason, gap = {
            "bull": ("support", "新客户可能分散存量风险", "核对新增客户收入占比"),
            "bear": ("oppose", "现有变化也可能来自一次性合同", "核对合同续期"),
            "industry": ("uncertain", "尚不能排除同业的季节性变化", "补充同业同期数据"),
            "finance": ("uncertain", "缺少收入分部的现金流对应关系", "核对回款周期"),
        }[role]
        value = {"stance": stance, "reason": reason, "refs": ["E1"], "gap": gap}
    return json.dumps(value, ensure_ascii=False)
