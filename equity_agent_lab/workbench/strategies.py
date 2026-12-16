"""Immutable strategy versions and their full-definition research bindings."""
from pathlib import Path

from ..backtest import METHOD, parse_strategy
from ..backtest.data import fingerprint
from ..providers import read_json
from .store import Conflict


_EXAMPLES = Path(__file__).resolve().parents[2] / "strategies"


def _key(name, version):
    # Different edits targeting the same version must collide in Store.put.
    return fingerprint(["strategy", name, version])


def _seed(store):
    for name in ("one-down", "three-down"):
        key = _key(name, 1)
        if store.find("strategies", key) is not None:
            continue
        spec = parse_strategy(read_json(_EXAMPLES / (name + ".json"))).to_dict()
        if spec["name"] != name or spec["version"] != 1:
            raise ValueError("示例策略名称或版本无效")
        try:
            store.put("strategies", key, {"definition": spec})
        except Conflict:
            # Another request can seed the same database concurrently.
            if store.get("strategies", key)["definition"] != spec:
                raise


def _public(row):
    spec = parse_strategy(row["definition"]).to_dict()
    if row["rev"] != 1 or row["id"] != _key(spec["name"], spec["version"]):
        raise ValueError("策略版本记录不一致")
    return {"id": row["id"], **spec}


def strategies(store) -> list[dict]:
    _seed(store)
    return sorted((_public(row) for row in store.all("strategies")),
                  key=lambda spec: (spec["name"], -spec["version"]))


def create_strategy(store, body: dict) -> dict:
    spec = parse_strategy(body).to_dict()
    _seed(store)
    name, version = spec["name"], spec["version"]
    if version > 1 and store.find("strategies", _key(name, version - 1)) is None:
        raise Conflict("策略版本须从 1 开始连续递增")
    return _public(store.put("strategies", _key(name, version), {"definition": spec}))


def strategy(store, key: str) -> dict:
    _seed(store)
    return _public(store.get("strategies", key))


def matches(result: dict, spec: dict) -> bool:
    """Match a verified M5 record by full definition, including training losers."""
    try:
        expected = parse_strategy({k: v for k, v in spec.items() if k != "id"}).to_dict()
        if "id" in spec and spec["id"] != _key(expected["name"], expected["version"]):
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
