"""Read-only, unauthenticated comparison of Binance public futures endpoints.

This intentionally keeps Binance Demo and live-public results in separate
records. It contains no account calls, signing code, API keys, or order methods.
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

HOSTS = {
    "demo_public": "https://demo-fapi.binance.com",
    "hummingbot_testnet_public": "https://testnet.binancefuture.com",
    "live_public": "https://fapi.binance.com",
}
# Public data only. No caller-provided URLs or credentials.
CASES = (
    ("demo_public", "/fapi/v1/time", {}),
    ("demo_public", "/fapi/v1/exchangeInfo", {}),
    ("hummingbot_testnet_public", "/fapi/v1/time", {}),
    ("hummingbot_testnet_public", "/fapi/v1/exchangeInfo", {}),
    ("hummingbot_testnet_public", "/fapi/v1/klines", {"symbol": "BTCUSDT", "interval": "15m", "limit": 1}),
    ("hummingbot_testnet_public", "/fapi/v1/premiumIndex", {"symbol": "BTCUSDT"}),
    ("hummingbot_testnet_public", "/fapi/v1/depth", {"symbol": "BTCUSDT", "limit": 5}),
    ("demo_public", "/fapi/v1/openInterest", {"symbol": "BTCUSDT"}),
    ("demo_public", "/fapi/v1/depth", {"symbol": "BTCUSDT", "limit": 5}),
    ("demo_public", "/futures/data/openInterestHist", {"symbol": "BTCUSDT", "period": "15m", "limit": 1}),
    ("demo_public", "/futures/data/takerlongshortRatio", {"symbol": "BTCUSDT", "period": "15m", "limit": 1}),
    ("demo_public", "/futures/data/takerBuySellVol", {"symbol": "BTCUSDT", "period": "15m", "limit": 1}),
    ("live_public", "/futures/data/openInterestHist", {"symbol": "BTCUSDT", "period": "15m", "limit": 1}),
    ("live_public", "/futures/data/takerlongshortRatio", {"symbol": "BTCUSDT", "period": "15m", "limit": 1}),
    ("live_public", "/futures/data/takerBuySellVol", {"symbol": "BTCUSDT", "period": "15m", "limit": 1}),
)


SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
CASES += tuple(
    (env, path, {"symbol": symbol, **extra})
    for env in ("demo_public", "live_public")
    for symbol in SYMBOLS
    for path, extra in (("/fapi/v2/ticker/price", {}), ("/fapi/v1/premiumIndex", {}),
                        ("/fapi/v1/fundingRate", {"limit": 1}))
)
CASES += (("live_public", "/fapi/v1/exchangeInfo", {}),)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _request(environment: str, path: str, params: dict[str, Any]) -> dict[str, Any]:
    if (environment, path, params) not in CASES:
        raise ValueError("unknown public route")
    query = urllib.parse.urlencode(params)
    url = HOSTS[environment] + path + ("?" + query if query else "")
    request = urllib.request.Request(url, headers={"User-Agent": "futures-ecosystem-poc/0.1"})
    started = time.monotonic()
    requested_at = datetime.now(timezone.utc).isoformat()
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=10) as response:
            raw = response.read()
            status = response.status
            content_type = response.headers.get("Content-Type")
    except urllib.error.HTTPError as error:
        raw = error.read()
        status = error.code
        content_type = error.headers.get("Content-Type")
    retrieved_at = datetime.now(timezone.utc).isoformat()
    elapsed_ms = round((time.monotonic() - started) * 1000, 2)
    try:
        body: Any = json.loads(raw)
        body_kind = "json"
    except (json.JSONDecodeError, UnicodeDecodeError):
        body = raw.decode("utf-8", errors="replace")
        body_kind = "text"
    if isinstance(body, list):
        sample_fields = sorted(body[0].keys()) if body and isinstance(body[0], dict) else []
        sample = body[:1]
    elif isinstance(body, dict):
        sample_fields = sorted(body.keys())
        sample = body
    else:
        sample_fields = []
        sample = body[:100] if isinstance(body, str) else None
    if path.endswith("exchangeInfo") and isinstance(body, dict):
        sample = {
            "timezone": body.get("timezone"),
            "serverTime": body.get("serverTime"),
            "symbols": [
                {
                    "symbol": symbol.get("symbol"),
                    "status": symbol.get("status"),
                    "filters": [
                        item for item in symbol.get("filters", [])
                        if item.get("filterType") in {"LOT_SIZE", "MARKET_LOT_SIZE", "MIN_NOTIONAL", "NOTIONAL", "PRICE_FILTER"}
                    ],
                }
                for symbol in body.get("symbols", [])
                if symbol.get("symbol") in {"BTCUSDT", "ETHUSDT", "SOLUSDT"}
            ],
        }
        sample_fields = ["serverTime", "symbols", "timezone"]
    return {
        "environment": environment,
        "method": "GET",
        "path": path,
        "params": params,
        "http_status": status,
        "content_type": content_type,
        "body_kind": body_kind,
        "body_bytes": len(raw),
        "sample_fields": sample_fields,
        "sample": sample,
        "retrieved_at": retrieved_at,
        "requested_at": requested_at,
        "elapsed_ms": elapsed_ms,
        "authenticated": False,
        "order_action": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--include-live-public", action="store_true")
    parser.add_argument("--include-legacy-public", action="store_true")
    parser.add_argument("--filters-only", action="store_true",
                        help="Only rule, price and funding checks")
    args = parser.parse_args()
    allowed = {"demo_public"}
    if args.include_live_public:
        allowed.add("live_public")
    if args.include_legacy_public:
        allowed.add("hummingbot_testnet_public")
    results = []
    for env, path, params in CASES:
        if env not in allowed:
            continue
        if args.filters_only and (not path.startswith("/fapi/") or
                                  path.endswith(("depth", "openInterest", "klines"))):
            continue
        try:
            result = _request(env, path, params)
            results.append(result)
            if result["http_status"] in {401, 403, 418, 429, 451}:
                break
        except (OSError, TimeoutError) as error:
            results.append({
                "environment": env,
                "method": "GET",
                "path": path,
                "params": params,
                "network_error": type(error).__name__,
                "error": "network failure",
                "retrieved_at": datetime.now(timezone.utc).isoformat(),
                "authenticated": False,
                "order_action": False,
            })
    print(json.dumps({
        "schema_version": 1,
        "run_at": datetime.now(timezone.utc).isoformat(),
        "note": "Demo and live-public responses are separate; never use this artifact as an account snapshot or trading signal.",
        "results": results,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
