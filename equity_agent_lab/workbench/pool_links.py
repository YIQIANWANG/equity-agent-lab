"""Read-only, point-in-time references to existing experiments and paper accounts."""
import re
from collections import Counter
from datetime import datetime, timedelta

from ..backtest import METHOD, parse_strategy
from ..backtest.data import fingerprint
from ..backtest.strategy import strategy_key
from ..market import SHANGHAI, _day
from ..periodic.history import _matches, _open_record, is_synthetic
from .lab import _detail as lab_detail
from .paper import _CLOSE
from .reports import check_research_text
from .strategies import _public as public_strategy

_INVALID = (ValueError, KeyError, TypeError, AttributeError, IndexError, ArithmeticError, OSError)
_FEEDS = ("synthetic", "tencent", "eastmoney")


def _identity(row):
    return row["name"], row["version"]


def _label(entry, row, day):
    spec = parse_strategy({k: v for k, v in row.items() if k != "id"})
    spec.check_universe(entry["symbol"], day)
    key = strategy_key(spec.name, spec.version)
    if row.get("id", key) != key:
        raise ValueError
    if entry["strategy"] and (entry["strategy"] != dict(id=key, name=spec.name, version=spec.version)
                              or entry["strategy_sha256"] != fingerprint(dict(spec.to_dict(), id=key))):
        raise ValueError
    check_research_text(spec.name)
    return f"{spec.name} v{spec.version}"


def _phase(entry, rows, winner, selected, as_of, train_end, end, at):
    if (entry["symbol"] not in selected
            or not _day(as_of) < _day(train_end) < _day(end) <= at.date()):
        raise ValueError
    candidates = {_identity(row): row for row in rows}
    if len(candidates) != len(rows) or _identity(winner) not in candidates:
        raise ValueError
    # The research pool follows the winning strategy. In the observation pool
    # a losing candidate has evidence only up to the end of training.
    chosen = _identity(entry["strategy"] or winner)
    label = _label(entry, candidates[chosen], as_of)
    scope = f"样本外至 {end}" if chosen == _identity(winner) else f"仅训练至 {train_end}"
    return f"{label} · {scope}"


def _record(entry, match, at):
    saved, row = _open_record(*match)
    if saved > at:
        raise ValueError
    if row["method"] == METHOD:
        if (row["symbol"] != entry["symbol"] or row["source"] not in _FEEDS
                or row["currency"] != "CNY" or not re.fullmatch("[0-9a-f]{64}", row["input_sha256"])
                or not _day(row["start"]) < _day(row["end"]) <= at.date()):
            raise ValueError
        label = _label(entry, row["strategy"], row["start"])
        return f'单股回测 · {label} · {row["start"]} 至 {row["end"]}', is_synthetic(row)

    selection, train, test = row["selection"], row["training"], row["out_of_sample"]
    selected = selection["selected"]
    if (row["engine"] != METHOD or selection["unavailable"] != [] or entry["symbol"] not in selected
            or train["anchor"] != selection["as_of"] or test["anchor"] != train["end"]
            or train["benchmark_source"] != test["benchmark_source"]
            or train["benchmark_source"] not in ("synthetic", "csindex")
            or any(item["source"] not in _FEEDS for item in selection["evidence"].values())):
        raise ValueError
    for phase in (train, test):
        if (set(phase["inputs"]) != set(selected)
                or any(item["source"] != selection["evidence"][code]["source"]
                       for code, item in phase["inputs"].items())
                or any(set(item["securities"]) != set(selected) for item in phase["results"])):
            raise ValueError
    rows = [item["strategy"] for item in train["results"]]
    tested, = test["results"]
    if tested["strategy"] not in rows or _identity(tested["strategy"]) != _identity(train["winner"]):
        raise ValueError
    label = _phase(entry, rows, train["winner"], selected, selection["as_of"], train["end"], test["end"], at)
    return f"组合验证 · {label}", is_synthetic(row)


def _experiment(entry, key, row, at):
    detail = lab_detail(row, key)
    config, result = detail["config"], detail["result"]
    rows = config["strategies"]
    if (not result or config["source"] not in ("sample", "online")
            or list(map(_identity, rows)) != list(map(_identity, result["training"]))
            or not result["scenarios"]
            or any(_identity(r) != _identity(result["winner"]) for r in result["scenarios"])):
        raise ValueError
    label = _phase(entry, rows, result["winner"], detail["selected"], config["plan"]["as_of"],
                   config["train_end"], config["end"], at)
    return f"策略实验 · {label}", config["source"] == "sample"


def _account(store, entry, key, row, at):
    # No seeding, catch-up or replay while looking up an existing account.
    symbol, strategy_id = row["symbol"], row["strategy_id"]
    activated = datetime.fromisoformat(row["activated_at"])
    if (symbol != entry["symbol"] or key != fingerprint(["paper", strategy_id, symbol])
            or activated > datetime.fromisoformat(row["updated"])):
        raise ValueError
    activated = activated.astimezone(SHANGHAI)
    first = activated.date() + timedelta(days=int(activated.time() >= _CLOSE))
    if row["start"] != first.isoformat():
        raise ValueError
    version = store.get("strategies", strategy_id)
    spec = public_strategy(version)
    if (datetime.fromisoformat(version["updated"]) > at or spec["id"] != strategy_id
            or fingerprint(spec) != row["strategy_sha256"] or _identity(spec) != _identity(row)):
        raise ValueError
    label = _label(entry, spec, activated.date().isoformat())
    if row["as_of"] is None:
        if row["source"] is not None or row["input_sha256"] is not None or row["curve"]:
            raise ValueError
        status = "未结算"
    else:
        if (row["source"] not in ("synthetic", "tencent") or row["curve"][-1]["date"] != row["as_of"]
                or not re.fullmatch("[0-9a-f]{64}", row["input_sha256"])
                or not first <= _day(row["as_of"]) <= at.date()):
            raise ValueError
        status = f'结算至 {row["as_of"]}'
    return f"前向模拟 · {label} · {status}", row["source"] == "synthetic"


def _target(store, entry, kind, key, row, at):
    at = at.astimezone(SHANGHAI)
    if kind == "record":
        label, synthetic = _record(entry, row, at)
    else:
        if row["id"] != key or datetime.fromisoformat(row["updated"]) > at:
            raise ValueError
        if kind == "lab":
            label, synthetic = _experiment(entry, key, row, at)
        else:
            label, synthetic = _account(store, entry, key, row, at)
    return dict(kind=kind, id=key, label=label, synthetic=synthetic)


def _records(store, prefix=""):
    # One directory scan, retaining the same cross-method ambiguity rule as read_record.
    files = list(_matches(store.root / "results", prefix))
    counts = Counter(key for _, _, key in files)
    for path, method, key in files:
        if method in (METHOD, "holdout-v1") and counts[key] == 1:
            yield path, method, key


def resolve_link(store, entry, kind, key, at):
    try:
        if not re.fullmatch("[0-9a-f]{64}", key) or kind not in ("record", "lab", "paper"):
            raise ValueError
        if kind == "record":
            row, = _records(store, key)
        else:
            row = store.get(kind, key)
        return _target(store, entry, kind, key, row, at)
    except _INVALID:
        raise ValueError("关联目标不可用，或与股票、入选范围及策略版本不符") from None


def options(store, entry, at):
    items = []
    for match in _records(store):
        try:
            items.append(_target(store, entry, "record", match[2], match, at))
        except _INVALID:
            continue
    for kind, rows in store.snapshot("lab", "paper").items():
        for row in rows:
            try:
                items.append(_target(store, entry, kind, row["id"], row, at))
            except _INVALID:
                continue
    return sorted(items, key=lambda item: (item["kind"], item["label"], item["id"]))
