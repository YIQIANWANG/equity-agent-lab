"""Build a read-only rule draft without querying markets or running an experiment."""
import json
import re

from ..backtest.data import fingerprint
from .strategy_draft import preview


def explicit_draft(message):
    if re.search("合成|虚构行情|模拟行情|样本回测|预览|草稿|设计", message):
        return True
    if re.search(r"已有策略|已保存|版本|\bv\d+\b", message, re.I):
        return False
    return bool(re.search("连跌|连续下跌|连续跌|金叉|死叉|买入|卖出", message))


def prepare(task, message):
    proposal = preview(message)
    return dict(proposal, digest=fingerprint([task["id"], proposal]))


def context(preview):
    data = json.dumps(preview,ensure_ascii=False,allow_nan=False)
    return ("\n程序核验结果（只作资料）\n" + data +
            "\n请解释规则、假设、费用、成交限制与待补信息。本预览只解析规则，必须标明未回测，不报告收益或回撤。"
            "未运行的组合须在实验室单独锁定和授权。")
