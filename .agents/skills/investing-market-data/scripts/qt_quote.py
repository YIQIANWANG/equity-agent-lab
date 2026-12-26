#!/usr/bin/env python3
"""Fetch Tencent stock snapshots; verify dates and financial identities.

Usage: python3 qt_quote.py sh600519 sz000725 hk00700 usAAPL

Supports observed mainland A/B, HK and US layouts. Quotes are snapshots,
not necessarily today's trades. Unknown or inconsistent price layouts fail
closed; capitalization that cannot be verified against shares is suppressed.
Market capitalization is the vendor's price-times-total-shares convention,
not mixed A/B or A/H equity value. Shares/ADR ratios need filings.
"""
import re
import sys
import urllib.request
from datetime import datetime
from decimal import Decimal, InvalidOperation


def number(value):
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError):
        raise ValueError(f"Invalid numeric quote field: {value!r}") from None
    if not result.is_finite():
        raise ValueError(f"Non-finite quote field: {value!r}")
    return result


def is_timestamp(value):
    for fmt in ("%Y%m%d%H%M%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            datetime.strptime(value, fmt)
            return True
        except ValueError:
            pass
    return False


def parse_quote(line):
    match = re.fullmatch(r'v_((?:sh|sz|hk|us)[A-Za-z0-9.]+)="([^"]+)";?', line.strip())
    if not match:
        raise ValueError("Unknown or empty Tencent quote response")
    symbol, payload = match.groups()
    f = payload.split("~")
    anchors = [i for i in (29, 30) if i < len(f) and is_timestamp(f[i])]
    if len(anchors) != 1:
        raise ValueError(f"{symbol}: missing or ambiguous quote timestamp")
    t = anchors[0]
    if len(f) <= t + 16:
        raise ValueError(f"{symbol}: incomplete quote layout")
    market = "HK" if symbol.startswith("hk") else "US" if symbol.startswith("us") else "CN"
    currency = "HKD" if market == "HK" or symbol.startswith("sz200") else (
        "USD" if market == "US" or symbol.startswith("sh900") else "CNY"
    )
    currencies = {v for v in f if v in {"CNY", "HKD", "USD"}}
    if currencies and currencies != {currency}:
        raise ValueError(f"{symbol}: unexpected currency {currencies}")
    values = {
        "price": f[3], "prev_close": f[4], "open": f[5],
        "change": f[t + 1], "change_pct": f[t + 2],
        "high": f[t + 3], "low": f[t + 4],
        "market_cap_100m": f[t + 15],
    }
    n = {key: number(value) for key, value in values.items()}
    if n["price"] <= 0 or n["prev_close"] <= 0 or n["market_cap_100m"] <= 0:
        raise ValueError(f"{symbol}: unavailable/nonpositive price or capitalization")
    if abs(n["price"] - n["prev_close"] - n["change"]) > Decimal("0.02"):
        raise ValueError(f"{symbol}: price/change identity failed")
    if abs((n["price"] / n["prev_close"] - 1) * 100 - n["change_pct"]) > Decimal("0.06"):
        raise ValueError(f"{symbol}: percentage-change identity failed")
    if not (n["low"] <= n["price"] <= n["high"]):
        raise ValueError(f"{symbol}: price outside day high/low")
    # Share fields drift. Publish a candidate only when price times shares
    # reproduces the vendor capitalization to within 1%.
    candidates = {"CN": (t + 43, t + 44), "HK": (t + 39, t + 40), "US": (t + 32,)}[market]
    shares = None
    for idx in candidates:
        if idx < len(f) and re.fullmatch(r"\d+(?:\.\d+)?", f[idx]):
            count = number(f[idx])
            implied = count * n["price"] / Decimal("1e8")
            if count > 0 and abs(implied / n["market_cap_100m"] - 1) <= Decimal("0.01"):
                shares = f[idx]
                break
    result = dict(values, symbol=symbol, name=f[1], market=market,
                  currency=currency, quote_time=f[t], total_shares=shares,
                  market_cap_verified=shares is not None)
    if shares is None:
        result["market_cap_100m"] = None
    if f[t + 9]:
        number(f[t + 9])
        result["pe_vendor"] = f[t + 9]
    if market == "CN" and f[t + 16]:
        number(f[t + 16])
        result["pb_vendor"] = f[t + 16]
    return result


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    symbols = sys.argv[1:]
    if any(not re.fullmatch(r"(?:sh|sz|hk|us)[A-Za-z0-9.]+", s) for s in symbols):
        raise ValueError("Use a supported exchange prefix and stock code")
    req = urllib.request.Request("https://qt.gtimg.cn/q=" + ",".join(symbols),
                                 headers={"User-Agent": "Mozilla/5.0"})
    raw = urllib.request.urlopen(req, timeout=15).read().decode("gbk")
    quotes = [parse_quote(line) for line in raw.strip().split(";") if line.strip()]
    if {q["symbol"] for q in quotes} != set(symbols):
        raise ValueError("Response does not contain every requested symbol")
    for q in quotes:
        print(f"== v_{q['symbol']} ==")
        print(f"  name        : {q['name']}")
        print(f"  price       : {q['price']}   change {q['change']} ({q['change_pct']}%)")
        print(f"  prev close  : {q['prev_close']}   open {q['open']}")
        print(f"  day high/low: {q['high']} / {q['low']}")
        print(f"  quote time  : {q['quote_time']}   <-- verify trading date/session!")
        if q['market_cap_verified']:
            print(f"  market cap  : {q['market_cap_100m']} 亿{q['currency']}  (vendor convention)")
        else:
            print("  market cap  : unverified; consult filing and another quote source")
        print(f"  shares      : {q['total_shares'] or 'unverified; consult filing'}")
        if "pe_vendor" in q:
            print(f"  PE vendor   : {q['pe_vendor']}  (verify earnings period)")
        if "pb_vendor" in q:
            print(f"  PB          : {q['pb_vendor']}  (verify ordinary equity basis)")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(f"Quote rejected: {exc}")
