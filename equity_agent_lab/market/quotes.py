"""Cross-check Tencent and Sina snapshots without treating timestamps as trade ticks."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from .common import SHANGHAI, DataError, Symbol, fetch_bytes
from .trading import session


@dataclass(frozen=True)
class Snapshot:
    name: str
    timestamp: datetime
    price: Decimal
    previous: Decimal
    opening: Decimal
    high: Decimal
    low: Decimal
    volume_lots: Decimal

    def __post_init__(self):
        prices = (self.price, self.previous, self.opening, self.high, self.low)
        if not self.name or not all(p.is_finite() and p > 0 for p in prices):
            raise DataError("名称缺失或报价非正，可能尚未成交或停牌")
        if not self.volume_lots.is_finite() or self.volume_lots < 0:
            raise DataError("成交量无效")
        if not (self.low <= self.price <= self.high and self.low <= self.opening <= self.high):
            raise DataError("报价或开盘价超出日内范围")

    @property
    def change_pct(self) -> Decimal:
        return (self.price - self.previous) / self.previous * 100


def _fields(raw: bytes, prefix: str, separator: str) -> list[str]:
    match = re.fullmatch(re.escape(prefix) + r'="([^"]+)";?', raw.decode("gbk").strip())
    if not match:
        raise DataError("行情为空或证券代码不符")
    return match[1].split(separator)


def _tencent(symbol: Symbol) -> Snapshot:
    raw = fetch_bytes("https://qt.gtimg.cn/q=" + symbol.vendor)
    f = _fields(raw, "v_" + symbol.vendor, "~")
    if f[2] != symbol.code or set(f) & {"USD", "CNY", "HKD"} != {"CNY"}:
        raise DataError("代码或报价币种与沪深 A 股不符")
    anchors = [i for i in (29, 30) if re.fullmatch(r"[0-9]{14}", f[i])]
    if len(anchors) != 1:
        raise DataError("行情时间缺失或不唯一")
    t = anchors[0]
    stamp = datetime.strptime(f[t], "%Y%m%d%H%M%S").replace(tzinfo=SHANGHAI)
    q = Snapshot(f[1], stamp, *(Decimal(f[i]) for i in (3, 4, 5, t + 3, t + 4, 6)))
    if (abs(q.price - q.previous - Decimal(f[t + 1])) > Decimal("0.02")
            or abs(q.change_pct - Decimal(f[t + 2])) > Decimal("0.06")):
        raise DataError("报价与涨跌信息不符")
    return q


def _sina(symbol: Symbol) -> Snapshot:
    raw = fetch_bytes("https://hq.sinajs.cn/list=" + symbol.vendor, referer="https://finance.sina.com.cn/")
    f = _fields(raw, "var hq_str_" + symbol.vendor, ",")
    stamp = datetime.strptime(f"{f[30]} {f[31]}", "%Y-%m-%d %H:%M:%S").replace(tzinfo=SHANGHAI)
    return Snapshot(f[0], stamp, *(Decimal(f[i]) for i in (3, 2, 1, 4, 5)), Decimal(f[8]) / 100)


def quote(symbol: Symbol, *, now=None) -> dict:
    warnings = []
    candidates = []
    for source, read in (("tencent", _tencent), ("sina", _sina)):
        try:
            candidates.append((source, read(symbol)))
        except DataError as error:
            warnings.append(f"{source} 不可用，{error}")
        except (IndexError, ValueError, InvalidOperation, OverflowError):
            warnings.append(f"{source} 快照字段或编码异常")
    if not candidates:
        raise DataError("；".join(warnings))

    stage, reference, now = session(now)
    settled = stage in ("closed", "pre_open", "post_close", "lunch_break", "opening_break")
    earliest = reference if settled else reference - timedelta(seconds=60)
    valid = []
    for source, item in candidates:
        if item.timestamp > now + timedelta(seconds=5):
            warnings.append(f"{source} 时间戳超前，已排除")
        elif item.timestamp.date() != reference.date() or item.timestamp < earliest:
            warnings.append(f"{source} 快照过期（{item.timestamp.isoformat()}），已排除")
        else:
            valid.append((source, item))
    if not valid:
        raise DataError(f"{stage} 无可用快照，参考时点 {reference.isoformat()}，" + "；".join(warnings))

    if len(valid) == 2:
        a, b = (item for _, item in valid)
        if a.previous != b.previous:
            raise DataError("腾讯与新浪昨收冲突，需核对除权与报价口径")
        if a.price != b.price:
            difference = abs(a.price - b.price) / max(a.price, b.price)
            if settled or a.timestamp == b.timestamp or difference > Decimal("0.01"):
                raise DataError(f"腾讯与新浪报价冲突（偏差 {difference:.2%}），停止合并")
            warnings.append("两源盘中报价时点和价格不同，采用较新快照。")
    else:
        warnings.append("仅一份快照通过校验，尚未独立交叉核实。")

    source, latest = max(valid, key=lambda pair: pair[1].timestamp)
    price_check = "single" if len(valid) == 1 else (
        "matched" if valid[0][1].price == valid[1][1].price else "different_times")
    return {
        "source": source, "session": stage, "reference_at": reference.isoformat(),
        "price_check": price_check,
        "source_times": {s: q.timestamp.isoformat() for s, q in valid},
        "freshness": "last_session" if settled else "recent",
        "age_seconds": max(0, int((now - latest.timestamp).total_seconds())),
        "warnings": warnings,
        "data": {
            "name": latest.name, "quote_time": latest.timestamp.isoformat(),
            "price": float(latest.price), "prev_close": float(latest.previous),
            "open": float(latest.opening), "high": float(latest.high), "low": float(latest.low),
            "change_pct": float(round(latest.change_pct, 4)), "volume_lots": float(latest.volume_lots),
        },
    }
