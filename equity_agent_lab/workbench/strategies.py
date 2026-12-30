"""Immutable strategy versions and their full-definition research bindings."""
from pathlib import Path

from ..backtest import METHOD, parse_strategy
from ..backtest.strategy import strategy_key
from ..providers import read_json
from .store import Conflict

EXAMPLES = Path(__file__).resolve().parents[2] / "examples/strategies"


def _missing_examples(store):
    for name in ("one-down", "three-down"):
        key = strategy_key(name, 1)
        if store is not None and store.find("strategies", key) is not None:
            continue
        spec = parse_strategy(read_json(EXAMPLES / (name + ".json"))).to_dict()
        if spec["name"] != name or spec["version"] != 1:
            raise ValueError("示例策略名称或版本无效")
        yield {"id": key, "definition": spec, "rev": 1}


def _seed(store):
    for row in _missing_examples(store):
        key, spec = row["id"], row["definition"]
        try:
            store.put("strategies", key, {"definition": spec})
        except Conflict:
            # Another request can seed the same database concurrently.
            if store.get("strategies", key)["definition"] != spec:
                raise


def _public(row):
    spec = parse_strategy(row["definition"]).to_dict()
    if row["rev"] != 1 or row["id"] != strategy_key(spec["name"], spec["version"]):
        raise ValueError("策略版本记录不一致")
    return {"id": row["id"], **spec}


def strategies(store, *, read_only=False) -> list[dict]:
    if not read_only:
        _seed(store)
    rows = store.all("strategies") if store is not None else []
    if read_only:
        # A fresh checkout has no database. Offer bundled versions without writing it.
        rows.extend(_missing_examples(store))
    return sorted((_public(row) for row in rows),
                  key=lambda spec: (spec["name"], -spec["version"]))


def create_strategy(store, body: dict) -> dict:
    spec = parse_strategy(body).to_dict()
    _seed(store)
    name, version = spec["name"], spec["version"]
    if version > 1 and store.find("strategies", strategy_key(name, version - 1)) is None:
        raise Conflict("策略版本须从 1 开始连续递增")
    return _public(store.put("strategies", strategy_key(name, version), {"definition": spec}))


def strategy(store, key: str, *, read_only=False) -> dict:
    if not read_only:
        _seed(store)
        return _public(store.get("strategies", key))
    row = store.find("strategies", key) if store is not None else None
    if row is None:
        row = next((r for r in _missing_examples(store) if r["id"] == key), None)
    if row is None:
        raise ValueError("找不到策略版本")
    return _public(row)


def matches(result: dict, spec: dict) -> bool:
    """Match a verified M5 record by full definition, including training losers."""
    try:
        expected = parse_strategy({k: v for k, v in spec.items() if k != "id"}).to_dict()
        if "id" in spec and spec["id"] != strategy_key(expected["name"], expected["version"]):
            return False
        if result["method"] == METHOD:
            rows = [result]
        elif result["method"] == "holdout-v1" and result["engine"] == METHOD:
            rows = result["training"]["results"]
        else:
            return False
        return any(parse_strategy(row["strategy"]).to_dict() == expected for row in rows)
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
