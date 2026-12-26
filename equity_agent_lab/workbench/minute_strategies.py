"""Immutable EMA strategies in a namespace separate from daily research versions."""
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..backtest.data import fingerprint
from ..market.minutes import INTERVALS
from .store import Conflict

_KIND = "minute_strategies"
Cost = Annotated[float, Field(ge=0, le=1000, allow_inf_nan=False)]


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_\u4e00-\u9fff.-]+$")
    version: int = Field(ge=1)
    interval: int
    fast: int = Field(ge=1, le=499)
    slow: int = Field(ge=2, le=500)
    commission_bps: Cost = 3.0
    minimum_commission: Cost = 5.0
    sell_tax_bps: Cost = 5.0
    transfer_bps: Cost = 0.1
    slippage_bps: Cost = 10.0

    @field_validator("interval")
    @classmethod
    def supported(cls, value):
        if value not in INTERVALS:
            raise ValueError("不支持的分钟周期")
        return value

    @model_validator(mode="after")
    def validate_terms(self):
        if self.fast >= self.slow:
            raise ValueError("快线周期必须小于慢线周期")
        for key in ("commission_bps", "minimum_commission", "sell_tax_bps", "transfer_bps", "slippage_bps"):
            precision = 2 if key == "minimum_commission" else 4
            if Decimal(str(getattr(self, key))).as_tuple().exponent < -precision:
                raise ValueError("最低佣金最多两位小数，费率和滑点最多四位小数")
        return self


_EXAMPLES = (
    Definition(name="ema-5m", version=1, interval=5, fast=3, slow=8),
    Definition(name="ema-15m", version=1, interval=15, fast=2, slow=5),
)


def _key(name, version):
    return fingerprint(["minute-strategy", name, version])


def _public(row):
    spec = Definition.model_validate(row["definition"])
    definition = spec.model_dump()
    if (row["rev"] != 1 or row["id"] != _key(spec.name, spec.version)
            or row["definition"] != definition or row["digest"] != fingerprint(definition)):
        raise ValueError("盘中策略版本或指纹不一致")
    return dict(definition, id=row["id"])


def _save(store, spec):
    definition = spec.model_dump()
    key = _key(spec.name, spec.version)
    return _public(store.put(_KIND, key, {"definition": definition, "digest": fingerprint(definition)}))


def _seed(store):
    for spec in _EXAMPLES:
        key = _key(spec.name, spec.version)
        if store.find(_KIND, key) is None:
            try:
                _save(store, spec)
            except Conflict:
                if _public(store.get(_KIND, key)) != dict(spec.model_dump(), id=key):
                    raise


def strategies(store):
    _seed(store)
    return sorted((_public(row) for row in store.all(_KIND)), key=lambda r: (r["name"], -r["version"]))


def strategy(store, key):
    _seed(store)
    return _public(store.get(_KIND, key))


def register(app, store):
    @app.get("/api/minute-strategies")
    def index():
        return strategies(store)

    @app.post("/api/minute-strategies")
    def create(body: Definition):
        _seed(store)
        if body.version > 1:
            previous = store.find(_KIND, _key(body.name, body.version - 1))
            if previous is None:
                raise Conflict("盘中策略的版本号须从 1 开始连续递增")
            _public(previous)
        return _save(store, body)
