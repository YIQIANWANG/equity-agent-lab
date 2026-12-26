"""Read each window on demand. Share the exchange calendar only within this run."""

from .. import market
from ..backtest.data import fingerprint, prepare_history
from ..market import DataError
from ..market.trading import trading_days
from .performance import _positive


def _check_daily(series):
    for key in ("frequency", "interval", "granularity"):
        value = series.get(key)
        if key in series and (not isinstance(value, str) or value.lower() not in ("d", "1d", "day", "daily")):
            raise ValueError("行情与基准都必须为日线")


def _window(rows, first, last):
    if not isinstance(rows, list):
        raise DataError("缺少日线列表")
    if any(not isinstance(r, dict) or not isinstance(r.get("date"), str) for r in rows):
        raise ValueError("日线记录缺少日期")
    return [r for r in rows if first <= r["date"] <= last]


class Inputs:
    """An explicit offline bundle never falls through to a network request."""

    def __init__(self, plan, end, bundle):
        self.start = plan["history_start"]
        self.suspended = plan.get("suspended_dates", {})
        self.bundle = bundle
        self.loaded = {}
        self.index_anchor = None
        first, last = market._interval(self.start, end)
        if bundle is None:
            self.sessions = trading_days(first, last)
        else:
            if not isinstance(bundle, dict) or not isinstance(bundle.get("histories"), dict):
                raise ValueError("离线输入缺少 histories")
            dates = bundle.get("sessions")
            if not isinstance(dates, list):
                raise ValueError("离线输入须提供 sessions 作为交易日历")
            days = [market._day(d) for d in dates]
            if days != sorted(set(days)) or any(d.weekday() >= 5 for d in days):
                raise ValueError("离线交易日历重复、逆序或包含周末")
            self.sessions = {d for d in days if first <= d <= last}
        self.dates = sorted(d.isoformat() for d in self.sessions)
        if plan["as_of"] not in self.dates or end not in self.dates:
            raise ValueError("选股日和评估结束日必须为交易日")

    def _history(self, code, end):
        if self.bundle is not None:
            raw = self.bundle["histories"].get(code)
            if not isinstance(raw, dict) or not isinstance(raw.get("missing_dates"), list):
                raise ValueError("缺少该成员历史日线或缺行标记，需核实退市及数据覆盖")
            if any(not isinstance(d, str) for d in raw["missing_dates"]):
                raise ValueError("缺行日期格式无效")
            return {**raw, "data": _window(raw.get("data"), self.start, end),
                    "missing_dates": [d for d in raw["missing_dates"] if self.start <= d <= end]}

        # Request subsequent dates only after membership / training decisions are frozen.
        prior = self.loaded.get(code)
        start = self.start if prior is None else self.dates[self.dates.index(prior["end"]) + 1]
        batch = market.get_history(code, start, end, sessions=self.sessions)
        if prior and prior["source"] != batch["source"]:
            # A short request can fail over independently. Only accept the original provider
            # on a full retry, and verify that all observations used earlier are unchanged.
            batch = market.get_history(code, self.start, end, sessions=self.sessions)
            if prior["source"] != batch["source"]:
                raise ValueError("分段数据源发生变化，拒绝静默混拼")
            prefix = _window(batch["data"], self.start, prior["end"])
            missing = [d for d in batch["missing_dates"] if d <= prior["end"]]
            if prefix != prior["data"] or missing != prior["missing_dates"]:
                raise ValueError("重新查询的历史区间已修订，无法沿用原选股或训练结果")
        elif prior:
            batch = {**batch, "start": self.start, "data": prior["data"] + batch["data"],
                     "missing_dates": prior["missing_dates"] + batch["missing_dates"]}
        self.loaded[code] = batch
        return batch

    def security(self, code, end):
        raw = self._history(code, end)
        _check_daily(raw)
        if raw.get("symbol") != code:
            raise ValueError("股票池代码与日线证券不符")
        confirmed = [d for d in self.suspended.get(code, []) if self.start <= d <= end]
        symbol, bars, digest = prepare_history(raw, confirmed)
        if [b.day.isoformat() for b in bars] != [d for d in self.dates if d <= end]:
            raise ValueError("成员日线与日历不符，请核对上市时间、停牌或退市遗漏")
        evidence = {"source": raw["source"], "history_sha256": digest,
                    "suspended_dates": sorted(confirmed)}
        return symbol, bars, evidence

    def financials(self, code, period, as_of):
        if self.bundle is None:
            report = market.get_financials(code, period, as_of=as_of)
        else:
            reports = self.bundle.get("financials")
            report = reports.get(code) if isinstance(reports, dict) else None
        if (not isinstance(report, dict) or report.get("symbol") != code
                or report.get("market") != code[-2:] or report.get("period") != period):
            raise ValueError("财务摘要缺失，或代码、交易所、报告期不匹配")
        return report

    def benchmark(self, code, start, end):
        if self.bundle is None:
            index = market.get_benchmark(code, start, end, sessions=self.sessions)
        else:
            index = self.bundle.get("benchmark")
        if (not isinstance(index, dict) or index.get("kind") != "benchmark"
                or index.get("symbol") != code or index.get("currency") != "CNY"
                or index.get("timezone") != "Asia/Shanghai"
                or index.get("source") not in ("csindex", "synthetic")):
            raise ValueError("请提供匹配的基准指数、来源、币种和时区")
        _check_daily(index)
        rows = _window(index.get("data"), start, end)
        if [r["date"] for r in rows] != [d for d in self.dates if start <= d <= end]:
            raise ValueError("基准日期与交易日历不完全一致")
        levels = [[r["date"], str(_positive(r.get("close"), "基准收盘点位").normalize())] for r in rows]
        if self.index_anchor is not None and self.index_anchor != levels[0]:
            raise ValueError("两段基准在样本分界日的收盘值不一致")
        self.index_anchor = levels[-1]
        digest = fingerprint([code, index["source"], levels])
        return rows, index["source"], digest
